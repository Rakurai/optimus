"""One domain path for an exact change and a scripted SDK search (#182, criteria 1-5).

The offline reference platform (``tests/reference_platform``) has no runner of its own. A directed
run and a search reach it through the same steps, and the platform's ledger is the independent
count of what was prepared, submitted and scored. Expected values come from the project's known
bytes and the platform's documented rules. Command spelling, field names and the search grant's
spelling are provisional; the grant spelling is in ``search_policy``.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from click.testing import Result

from clo.core.directed import review, run
from clo.core.git_ops import get_experiment_log
from clo.models.domain import Submission
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from tests.directed_support import (
    PLATFORM_DIR,
    Cli,
    Scratch,
    blob,
    grant_for,
    make_project,
    sha256,
)
from tests.git_record_support import Plugin, experiment_branch, write
from tests.reference_platform.project import (
    EVALUATOR_KEY,
    INPUT_BYTES,
    REQUEST,
    RUNNER_KEY,
    ReferenceProject,
    build,
)
from tests.reference_platform.refplatform import (
    PIPELINE,
    ReferenceAdapter,
    dump,
    log_entry,
    render_bytes,
)
from tests.scripted_run import ScriptedRun, optimize_cli, scripted_run

UNTINTED, TINTED = b'"strength": 0.0', b'"strength": 0.2'
RUN_ID = "run-shared"


def controls(changes: dict[str, object]) -> Callable[[Path], None]:
    """The scripted SDK editor's exact edit: the same file bytes a literal request produces."""

    def edit(worktree: Path) -> None:
        path = worktree / PIPELINE
        pipeline = json.loads(path.read_text())
        for dotted, value in changes.items():
            node, _, key = dotted.partition(".")
            pipeline["nodes"][node][key] = value
        path.write_text(dump(pipeline))

    return edit


def search_policy(
    path: Path, *, targets: tuple[str, ...] = ("tint.strength",), replicas: int = 1
) -> Path:
    """The caller's grant for a search, written outside the worktree the editor can reach."""
    path.write_text(
        "objective:\n  primary_metric: score\n"
        "stop_conditions:\n  max_iterations: 1\n  max_abandoned_iterations: 1\n  check_retry_cap: 1\n"
        f"grant:\n  targets: [{', '.join(targets)}]\n"
        f"  work: {{submissions: 1, replicas: {replicas}, outputs: {replicas}}}\n"
    )
    return path


@dataclass
class Search:
    project: ReferenceProject
    plugin: Plugin
    scratch: Scratch
    policy: Path

    def run(self, edit: Callable[[Path], None]) -> tuple[ScriptedRun, Result]:
        with scripted_run(self.plugin, {"exp-001": [edit]}) as scripted:
            done = optimize_cli(
                self.plugin, "--run-id", RUN_ID, "--from", self.project.base,
                "--policy", str(self.policy), "--output", "json",
            )  # fmt: skip
        return scripted, done

    def pipelines_submitted(self) -> list[object]:
        return [job["pipeline_sha256"] for job in self.scratch.submissions()]

    def leaf_files(self, name: str) -> list[Path]:
        root = self.project.root / "clo" / "output" / RUN_ID / "exp-001"
        return sorted(root.glob(f"attempt-*/{name}"))


@pytest.fixture
def search(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Search:
    project = build(tmp_path / "search-project")
    scratch = Scratch(tmp_path / "search-scratch")
    monkeypatch.setenv("REFERENCE_LEDGER", str(scratch.ledger))
    monkeypatch.syspath_prepend(str(PLATFORM_DIR))
    policy = search_policy(tmp_path / "search-policy.yaml")
    return Search(project, Plugin(project.root, tmp_path / "unused"), scratch, policy)


@dataclass
class World:
    project: ReferenceProject
    scratch: Scratch
    cli: Cli

    def authorized(self, request: dict[str, object] = REQUEST) -> tuple[dict, dict]:
        document = self.cli.review(request).json()
        return document, grant_for(document)

    def jobs(self) -> int:
        return len(self.scratch.submissions())


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(*make_project(tmp_path / "directed"))


def _prepared_before_every_submission(scratch: Scratch) -> bool:
    """Each job was preceded by the platform's own validation of the same pipeline bytes."""
    seen: set[object] = set()
    for entry in scratch.ledger_entries():
        if entry["kind"] == "validate":
            seen.add(entry["pipeline_sha256"])
        elif entry["kind"] == "submit" and entry["pipeline_sha256"] not in seen:
            return False
    return True


class TestOneDomainPathForBothDrivers:
    def test_an_exact_change_and_a_scripted_search_prepare_validate_and_submit_the_same_bytes(
        self, world: World, search: Search, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        env = {RUNNER_KEY: "runner-value", EVALUATOR_KEY: "evaluator-value"}
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        base_bytes = blob(world.project.root, world.project.base, PIPELINE)
        edited = base_bytes.replace(UNTINTED, TINTED)
        expected = render_bytes(edited, INPUT_BYTES)

        reviewed = world.cli.review(REQUEST, extra_env=env).json()
        ran = world.cli.run(reviewed, grant_for(reviewed), "op-exact", extra_env=env).json()
        scripted, done = search.run(controls({"tint.strength": 0.2}))

        assert world.project.base == search.project.base
        assert done.exit_code == 0, done.stderr
        assert world.scratch.evaluations() == []
        assert [e["env"] for e in search.scratch.evaluations()] == [[EVALUATOR_KEY]] * 2
        assert [job["pipeline_sha256"] for job in world.scratch.submissions()] == [sha256(edited)]
        assert search.pipelines_submitted() == [sha256(base_bytes), sha256(edited)]
        for scratch in (world.scratch, search.scratch):
            assert _prepared_before_every_submission(scratch)
            for job in scratch.submissions():
                assert job["source_sha256"] == sha256(INPUT_BYTES)
                assert job["env"] == [RUNNER_KEY]
        [directed_job] = world.scratch.submissions()
        _, searched_job = search.scratch.submissions()
        assert directed_job["seeds"] == searched_job["seeds"]
        [attempt] = ran["attempts"]
        [out] = [f for f in attempt["files"] if f["path"].endswith("out.txt")]
        assert (world.project.root / out["path"]).read_bytes() == expected
        [searched_out] = search.leaf_files("out.txt")
        assert searched_out.read_bytes() == expected
        [searched_settings] = search.leaf_files("settings.json")
        directed_settings = next(f for f in attempt["files"] if f["path"].endswith("settings.json"))
        assert searched_settings.read_bytes() == (
            world.project.root / directed_settings["path"]
        ).read_bytes()
        (record,) = get_experiment_log(experiment_branch(RUN_ID), cwd=search.project.root)
        assert record.primary_after == 0.8  # noqa: PLR2004
        assert scripted.kinds("exp-001") == ["opening", "evaluation"]


@pytest.mark.parametrize(
    ("edit", "mentions", "grant"),
    [
        pytest.param(lambda _wt: None, "changes nothing", {}, id="unchanged"),
        pytest.param(
            controls({"tint.strength": 0.2, "sampler.steps": 25}),
            "sampler.steps",
            {},
            id="target_not_granted",
        ),
        pytest.param(
            controls({"tint.strength": 0.2, "sampler.replicas": 2}),
            "replica",
            {"targets": ("tint.strength", "sampler.replicas")},
            id="more_work_than_granted",
        ),
        pytest.param(
            lambda wt: (
                controls({"tint.strength": 0.2})(wt),
                write("clo/policy.yaml", "grant:\n  targets: [sampler.steps]\n")(wt),
            ),
            "clo/policy.yaml",
            {},
            id="editor_rewrites_its_own_grant",
        ),
    ],
)
def test_a_search_candidate_beyond_the_callers_grant_submits_nothing(
    search: Search, edit: Callable[[Path], None], mentions: str, grant: dict[str, tuple[str, ...]]
) -> None:
    search_policy(search.policy, **grant)  # type: ignore[arg-type]
    base_bytes = blob(search.project.root, search.project.base, PIPELINE)

    scripted, done = search.run(edit)

    assert done.exit_code == 0, done.stderr
    assert scripted.kinds("exp-001") == ["opening", "check"]
    assert mentions in scripted.turns_of("exp-001")[1].text
    (record,) = get_experiment_log(experiment_branch(RUN_ID), cwd=search.project.root)
    assert (record.outcome, record.abandon_reason) == ("abandoned", "check_burnout")
    assert search.pipelines_submitted() == [sha256(base_bytes)]
    assert len(search.scratch.evaluations()) == 1


def test_a_lost_reply_halts_a_search_and_the_job_is_never_submitted_again(
    search: Search, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REFERENCE_FAULT", "raise_after_submit@2")

    scripted, done = search.run(controls({"tint.strength": 0.2}))

    assert done.exit_code == 2  # noqa: PLR2004
    assert scripted.kinds("exp-001") == ["opening"]
    assert len(search.scratch.submissions()) == 2  # noqa: PLR2004
    assert get_experiment_log(experiment_branch(RUN_ID), cwd=search.project.root) == []


class TestEffectsAndWork:
    def test_review_names_the_effects_and_a_grant_that_omits_one_is_refused_unsubmitted(
        self, world: World
    ) -> None:
        assert world.cli.review(REQUEST).json()["targets"] == ["tint.strength"]
        review_doc, grant = world.authorized({"set": {"sampler.steps": 25}})
        assert review_doc["targets"] == ["sampler.steps"]
        assert review_doc["blockers"] == []
        grant["targets"] = ["tint.strength"]

        error = world.cli.run(review_doc, grant, "op-target").refusal()

        assert "sampler.steps" in str(error["message"])
        assert error["code"] != "GRANT_INVALID"
        assert world.jobs() == 0

    @pytest.mark.parametrize(
        ("seed", "policy"),
        [("fixed:0", {"sampler.seed": 0}), ("random", {"sampler.seed": "draw"})],
        ids=["explicit_zero", "requested_draw"],
    )
    def test_realized_seeds_are_recorded_per_replica_and_location_beside_the_policy(
        self, world: World, seed: str, policy: dict[str, object]
    ) -> None:
        request = {"set": {"sampler.seed": seed, "sampler.replicas": 2}}
        review_doc, grant = world.authorized(request)
        assert review_doc["seed"] == policy
        assert review_doc["expected_work"] == {"submissions": 1, "replicas": 2, "outputs": 2}

        ran = world.cli.run(review_doc, grant, "op-seed").json()

        [job] = world.scratch.submissions()
        [attempt] = ran["attempts"]
        assert ran["outcome"] == "succeeded"
        assert ran["reviewed_seed"] == policy
        assert attempt["seeds"] == job["seeds"]
        assert [(s["replica"], s["location"]) for s in attempt["seeds"]] == [
            (0, "sampler.seed"),
            (1, "sampler.seed"),
        ]
        values = [s["value"] for s in attempt["seeds"]]
        assert (values == [0, 0]) if seed == "fixed:0" else len(set(values)) == len(values)
        assert [o["slot"] for o in attempt["outputs"]] == ["replica-0", "replica-1"]
        assert world.cli.show(ran["iteration_id"]).json()["attempts"] == ran["attempts"]

    def test_a_success_report_with_a_gap_in_an_output_slot_is_not_a_success(
        self, world: World
    ) -> None:
        review_doc, grant = world.authorized({"set": {"sampler.replicas": 2}})

        ran = world.cli.run(review_doc, grant, "op-gap", fault="gap_in_last_output").json()

        [attempt] = ran["attempts"]
        assert ran["outcome"] in ("failed", "uncertain")
        assert [(o["slot"], o["file"] is None) for o in attempt["outputs"]] == [
            ("replica-0", False),
            ("replica-1", True),
        ]
        present = [f for f in attempt["files"] if f["path"].endswith("out.txt")]
        assert [f["status"] for f in present] == ["verified"]
        assert world.jobs() == 1
        replay = world.cli.run(review_doc, grant, "op-gap").json()
        assert replay["attempts"] == ran["attempts"]
        assert world.jobs() == 1


def _with(change: Callable[[RunnerOutput], object]) -> Callable[..., ReferenceAdapter]:
    class Reporting(ReferenceAdapter):
        def run(  # type: ignore[override]
            self, plugin_dir: Path, manifest: object, config: ExecutionConfig
        ) -> object:
            return change(super().run(plugin_dir, manifest, config))

    return lambda _manifest: Reporting()


def _facts(output: RunnerOutput, **update: object) -> RunnerOutput:
    facts = output.execution
    assert facts is not None
    return output.model_copy(update={"execution": facts.model_copy(update=update)})


def _submission_state(state: str) -> Callable[[RunnerOutput], object]:
    def change(output: RunnerOutput) -> object:
        assert output.execution is not None
        [receipt] = output.execution.submissions
        return _facts(output, submissions=[receipt.model_copy(update={"state": state})])

    return change


def _no_submissions(output: RunnerOutput) -> object:
    return _facts(output, submissions=[])


def _excess_submission(output: RunnerOutput) -> object:
    log_entry({"kind": "submit", "token": "extra", "job": "job-9999", "pipeline_sha256": "",
               "source_sha256": "", "seeds": [], "env": []})  # fmt: skip
    assert output.execution is not None
    extra = Submission(replica=0, reference="job-9999", state="accepted")
    return _facts(output, submissions=[*output.execution.submissions, extra])


def _duplicate_receipt(output: RunnerOutput) -> object:
    assert output.execution is not None
    return _facts(output, submissions=[*output.execution.submissions] * 2)


def _malformed(_output: RunnerOutput) -> object:
    return {"outcome": "succeeded"}


def _without_facts(output: RunnerOutput) -> object:
    return output.model_copy(update={"execution": None})


def _raises(_output: RunnerOutput) -> object:
    raise RuntimeError("credential-in-the-exception-text")


@pytest.mark.parametrize(
    ("change", "allowed", "jobs"),
    [
        pytest.param(_submission_state("rejected"), {"failed", "uncertain"}, 1, id="rejected_ack"),
        pytest.param(_submission_state("unknown"), {"uncertain"}, 1, id="unknown_ack"),
        pytest.param(_no_submissions, {"uncertain"}, 1, id="no_receipt"),
        pytest.param(_excess_submission, {"uncertain"}, 2, id="a_second_job_on_the_replica"),
        pytest.param(_duplicate_receipt, {"uncertain"}, 1, id="a_duplicated_receipt"),
        pytest.param(_malformed, {"uncertain"}, 1, id="malformed_report"),
        pytest.param(_without_facts, {"uncertain"}, 1, id="report_without_execution_facts"),
        pytest.param(_raises, {"uncertain"}, 1, id="raised_exception"),
    ],
)
def test_a_contradictory_or_unusable_report_never_succeeds_resubmits_or_loses_files(
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[RunnerOutput], object],
    allowed: set[str],
    jobs: int,
) -> None:
    monkeypatch.setenv("REFERENCE_LEDGER", str(world.scratch.ledger))
    load = _with(change)
    root = world.project.root
    reviewed = review(root, world.project.base, REQUEST, load).model_dump(mode="json")
    grant = grant_for(reviewed)

    done = run(root, reviewed, grant, "op-report", load)

    assert done.outcome in allowed
    assert world.jobs() == jobs
    [attempt] = done.attempts
    assert any(f.path.endswith("out.txt") and f.status == "verified" for f in attempt.files)
    assert "credential-in-the-exception-text" not in done.model_dump_json()
    assert run(root, reviewed, grant, "op-report", load) == done
    assert world.jobs() == jobs


class TestReopenAndRepeat:
    def test_a_replay_reports_removed_media_as_missing_not_as_verified(self, world: World) -> None:
        review_doc, grant = world.authorized()
        first = world.cli.run(review_doc, grant, "op-1").json()
        [out] = [f for f in first["attempts"][0]["files"] if f["path"].endswith("out.txt")]
        (world.project.root / out["path"]).unlink()

        replay = world.cli.run(review_doc, grant, "op-1").json()

        statuses = {Path(f["path"]).name: f["status"] for f in replay["attempts"][0]["files"]}
        statuses.pop(".reference-journal.json")
        assert statuses == {"out.txt": "missing", "settings.json": "verified", "trace.txt": "verified"}
        assert replay["outcome"] == "succeeded"
        assert world.jobs() == 1

    def test_an_intentional_repeat_has_its_own_identities_and_leaves_the_first_intact(
        self, world: World
    ) -> None:
        review_doc, grant = world.authorized()
        first = world.cli.run(review_doc, grant, "op-1").json()

        second = world.cli.run(review_doc, grant, "op-2").json()

        assert world.jobs() == 2  # noqa: PLR2004
        for column in ("operation_id", "iteration_id"):
            assert first[column] != second[column]
        assert first["attempts"][0]["attempt_id"] != second["attempts"][0]["attempt_id"]
        jobs = world.scratch.submissions()
        assert jobs[0]["pipeline_sha256"] == jobs[1]["pipeline_sha256"]
        assert jobs[0]["token"] != jobs[1]["token"]
        assert world.cli.show(first["iteration_id"]).json()["attempts"] == first["attempts"]
        assert second["outcome"] == "succeeded"


def _plain_copy(tmp_path: Path) -> tuple[Cli, Scratch, Path]:
    project, scratch, _ = make_project(tmp_path / "source")
    copy = tmp_path / "plain"
    shutil.copytree(project.root, copy, ignore=shutil.ignore_patterns(".git"))
    (copy / "clo" / "policy.yaml").unlink()
    working = (copy / PIPELINE).read_bytes().replace(UNTINTED, TINTED)
    (copy / PIPELINE).write_bytes(working)
    return Cli(ReferenceProject(copy, "", ""), scratch), scratch, copy


def test_standalone_evaluation_runs_the_working_files_without_git_or_optimizer_settings(
    tmp_path: Path,
) -> None:
    standalone, scratch, copy = _plain_copy(tmp_path)
    working = (copy / PIPELINE).read_bytes()

    done = standalone("evaluate", "-o", "json")

    assert done.json()["aggregate_metrics"] == {"score": 0.8}
    [job] = scratch.submissions()
    assert job["pipeline_sha256"] == sha256(working)
    assert job["source_sha256"] == sha256(INPUT_BYTES)
    assert _prepared_before_every_submission(scratch)
    assert len(scratch.evaluations()) == 1
    assert not (copy / ".git").exists()
    [out] = sorted((copy / "clo" / "output").rglob("out.txt"))
    assert out.read_bytes() == render_bytes(working, INPUT_BYTES)


@pytest.mark.parametrize("fault", ["gap_in_last_output", "fail_with_partial"])
def test_standalone_evaluation_is_not_scored_after_a_report_that_is_not_a_success(
    tmp_path: Path, fault: str
) -> None:
    standalone, scratch, copy = _plain_copy(tmp_path)

    done = standalone("evaluate", "-o", "json", fault=fault)

    assert done.refusal()["code"] == "RUN_FAILED"
    assert len(scratch.submissions()) == 1
    assert scratch.evaluations() == []
    assert sorted((copy / "clo" / "output").rglob("settings.json"))
