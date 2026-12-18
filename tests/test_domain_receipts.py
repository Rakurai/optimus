"""How the shared domain steps settle a platform's report against its own receipts (#182, R3, R5).

A stub platform stands at the ``run`` seam and reports what the table says. The expected outcome
comes from the documented rule: a clear receipt set that contradicts a success claim fails, and a
set that cannot be trusted, or a platform's own uncertainty, is uncertain and never resubmitted.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from clo.core import domain
from clo.models.domain import (
    DomainContext,
    ExecutionFacts,
    OutputSlot,
    RealizedSeed,
    Submission,
    Work,
)
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest

SETTINGS: dict[str, object] = {"tint.strength": 0.2}
SEED: dict[str, str | int] = {"policy": "fixed", "value": 0}


class Stub:
    def __init__(self, output: object) -> None:
        self.output = output
        self.calls = 0

    def run(self, _plugin_dir: Path, _manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        self.calls += 1
        assert config.domain is not None
        return self.output  # type: ignore[return-value]


def receipt(replica: int, reference: str | None = "job-1", state: str = "accepted") -> Submission:
    return Submission(replica=replica, reference=reference, state=state)  # type: ignore[arg-type]


def report(
    receipts: list[Submission],
    *,
    outcome: str = "succeeded",
    replicas: int = 1,
    gap: bool = False,
    settings: dict[str, object] | None = None,
    root: Path | None = None,
    files: list[str] | None = None,
) -> RunnerOutput:
    slots = [
        OutputSlot(
            slot=f"replica-{r}",
            replica=r,
            file=None if gap and r == replicas - 1 else f"out/{r}.txt",
        )
        for r in range(replicas)
    ]
    facts = ExecutionFacts(
        outcome=outcome,  # type: ignore[arg-type]
        settings=SETTINGS if settings is None else settings,
        seed=SEED,
        submissions=receipts,
        seeds=[RealizedSeed(replica=r, location="sampler.seed", value=0) for r in range(replicas)],
        outputs=slots,
        files=files or [],
        standalone_root=root,
    )
    return RunnerOutput(exit_code=0, stdout="", stderr="", execution=facts)


def approved(jobs: int = 1, replicas: int = 1) -> DomainContext:
    return DomainContext(
        base_commit=None,
        candidate_digest="digest",
        inputs=[],
        targets=[],
        settings=SETTINGS,
        seed=SEED,
        facts={},
        limits=Work(submissions=jobs, replicas=replicas, outputs=replicas),
    )


def settled(
    tmp_path: Path,
    manifest_data: dict[str, object],
    output: object,
    *,
    jobs: int = 1,
    replicas: int = 1,
    leaf: bool = True,
) -> tuple[domain.Executed, Stub]:
    for r in range(replicas):
        (tmp_path / "out").mkdir(exist_ok=True)
        (tmp_path / "out" / f"{r}.txt").write_text(f"bytes {r}")
    stub = Stub(output)
    manifest = Manifest.model_validate(manifest_data)
    config = ExecutionConfig(policy_path=tmp_path / "policy.yaml", trace_dir=tmp_path / "traces")
    done = domain.execute(
        tmp_path,
        tmp_path / "out" if leaf else None,
        stub,
        tmp_path,
        manifest,
        config,
        approved(jobs, replicas),
    )
    return done, stub


@pytest.mark.parametrize(
    ("jobs", "replicas", "receipts"),
    [
        pytest.param(1, 2, [receipt(0), receipt(1)], id="two_replicas_in_one_job"),
        pytest.param(2, 2, [receipt(0, "job-1"), receipt(1, "job-2")], id="a_job_per_replica"),
    ],
)
def test_clear_receipts_for_every_replica_settle_as_succeeded(
    tmp_path: Path,
    sample_manifest_data: dict[str, object],
    jobs: int,
    replicas: int,
    receipts: list[Submission],
) -> None:
    done, stub = settled(tmp_path, sample_manifest_data, report(receipts, replicas=replicas), jobs=jobs, replicas=replicas)

    assert (done.outcome, done.detail) == ("succeeded", None)
    assert done.output is not None and done.output.execution == done.facts
    assert stub.calls == 1


@pytest.mark.parametrize(
    ("output", "outcome", "mentions"),
    [
        pytest.param(report([receipt(0, None)]), "uncertain", "job identity", id="missing_identity"),
        pytest.param(report([receipt(0, "a\nb")]), "uncertain", "job identity", id="malformed_identity"),
        pytest.param(report([receipt(0), receipt(0, "job-2")]), "uncertain", "beyond|two receipts", id="duplicate_replica"),
        pytest.param(report([receipt(0), receipt(1)]), "uncertain", "beyond", id="excess_replica"),
        pytest.param(report([receipt(0, state="unknown")]), "uncertain", "did not acknowledge", id="unknown"),
        pytest.param(report([]), "uncertain", "without a receipt", id="missing_receipt"),
        pytest.param(report([receipt(0, state="rejected")]), "failed", "rejected", id="rejected"),
        pytest.param(report([receipt(0)], gap=True), "failed", "no file", id="gap"),
        pytest.param(report([receipt(0)], settings={"tint.strength": 0.9}), "failed", "settings", id="settings"),
        pytest.param(report([receipt(0)], outcome="uncertain"), "uncertain", "could not establish", id="platform_uncertain"),
        pytest.param(report([], outcome="failed"), "failed", None, id="failed_before_submission"),
        pytest.param(report([receipt(0, None)], outcome="failed"), "uncertain", "job identity", id="failed_unidentified_job"),
    ],
)  # fmt: skip
def test_a_report_that_contradicts_its_receipts_never_succeeds(
    tmp_path: Path,
    sample_manifest_data: dict[str, object],
    output: RunnerOutput,
    outcome: str,
    mentions: str | None,
) -> None:
    done, stub = settled(tmp_path, sample_manifest_data, output)

    assert done.outcome == outcome
    if mentions:
        assert done.detail is not None
        assert any(word in done.detail for word in mentions.split("|"))
    assert done.facts == output.execution
    assert stub.calls == 1


def test_a_mixed_acknowledgement_is_uncertain_and_keeps_every_job_reference(
    tmp_path: Path, sample_manifest_data: dict[str, object]
) -> None:
    output = report([receipt(0, "job-1"), receipt(1, "job-2", "rejected")], replicas=2)

    done, _ = settled(tmp_path, sample_manifest_data, output, jobs=2, replicas=2)

    assert done.outcome == "uncertain"
    assert done.facts is not None
    assert [(s.reference, s.state) for s in done.facts.submissions] == [
        ("job-1", "accepted"),
        ("job-2", "rejected"),
    ]


def test_a_platform_that_owns_its_output_location_is_retained_without_an_engine_leaf(
    tmp_path: Path, sample_manifest_data: dict[str, object]
) -> None:
    done, _ = settled(tmp_path, sample_manifest_data, report([receipt(0)]), leaf=False)

    assert done.outcome == "succeeded"
    assert [(f.path, f.status) for f in done.files] == [("out/0.txt", "verified")]


def _slots(*named: tuple[int, str, str]) -> RunnerOutput:
    output = report([receipt(0), receipt(1)], replicas=2)
    assert output.execution is not None
    outputs = [OutputSlot(slot=s, replica=r, file=f) for r, s, f in named]
    return _facts_with(output, outputs)


def _facts_with(output: RunnerOutput, outputs: list[OutputSlot]) -> RunnerOutput:
    assert output.execution is not None
    return output.model_copy(
        update={"execution": output.execution.model_copy(update={"outputs": outputs})}
    )


@pytest.mark.parametrize(
    ("output", "outcome"),
    [
        pytest.param(
            _slots((0, "image", "out/0.txt"), (1, "image", "out/1.txt")),
            "succeeded",
            id="one_name_on_distinct_replicas",
        ),
        pytest.param(
            _slots((0, "image", "out/0.txt"), (0, "mask", "out/1.txt")),
            "succeeded",
            id="two_named_outputs_on_one_replica",
        ),
        pytest.param(
            _slots((0, "image", "out/0.txt"), (0, "image", "out/1.txt")),
            "failed",
            id="one_slot_twice_on_a_replica",
        ),
        pytest.param(
            _slots((0, "image", "out/0.txt"), (5, "image", "out/1.txt")),
            "failed",
            id="replica_beyond_the_authorized",
        ),
    ],
)
def test_output_slots_are_unique_per_replica_and_within_the_authorized_replicas(
    tmp_path: Path, sample_manifest_data: dict[str, object], output: RunnerOutput, outcome: str
) -> None:
    done, _ = settled(tmp_path, sample_manifest_data, output, jobs=1, replicas=2)

    assert done.outcome == outcome
    assert done.facts == output.execution


class TestStandaloneRoot:
    def _execute(
        self,
        tmp_path: Path,
        manifest_data: dict[str, object],
        output: RunnerOutput,
        leaf: Path | None,
    ) -> domain.Executed:
        project = tmp_path / "project"
        project.mkdir(exist_ok=True)
        config = ExecutionConfig(policy_path=project / "policy.yaml", trace_dir=project / "traces")
        manifest = Manifest.model_validate(manifest_data)
        return domain.execute(project, leaf, Stub(output), project, manifest, config, approved())

    def test_files_are_retained_relative_to_the_root_the_platform_chose_outside_the_project(
        self, tmp_path: Path, sample_manifest_data: dict[str, object]
    ) -> None:
        elsewhere = tmp_path / "elsewhere"
        (elsewhere / "out").mkdir(parents=True)
        (elsewhere / "out" / "0.txt").write_text("bytes")

        done = self._execute(
            tmp_path, sample_manifest_data, report([receipt(0)], root=elsewhere), None
        )

        assert (done.outcome, done.detail) == ("succeeded", None)
        assert [(f.path, f.status) for f in done.files] == [("out/0.txt", "verified")]

    def test_a_reported_file_that_leaves_the_chosen_root_is_not_followed(
        self, tmp_path: Path, sample_manifest_data: dict[str, object]
    ) -> None:
        elsewhere = tmp_path / "elsewhere"
        (elsewhere / "out").mkdir(parents=True)
        (elsewhere / "out" / "0.txt").write_text("bytes")
        (tmp_path / "unrelated.txt").write_text("not the platform's evidence")
        output = report([receipt(0)], root=elsewhere, files=["../unrelated.txt"])

        done = self._execute(tmp_path, sample_manifest_data, output, None)

        assert done.outcome == "failed"
        assert [f.path for f in done.files] == ["out/0.txt"]

    def test_a_directed_attempt_cannot_relocate_its_output(
        self, tmp_path: Path, sample_manifest_data: dict[str, object]
    ) -> None:
        elsewhere = tmp_path / "elsewhere"
        (elsewhere / "out").mkdir(parents=True)
        (elsewhere / "out" / "0.txt").write_text("bytes")
        leaf = tmp_path / "project" / "leaf"
        leaf.mkdir(parents=True)

        done = self._execute(
            tmp_path, sample_manifest_data, report([receipt(0)], root=elsewhere), leaf
        )

        assert done.outcome == "failed"
        assert done.detail is not None and "output location" in done.detail
        assert not any(f.path.startswith("out/") for f in done.files)
