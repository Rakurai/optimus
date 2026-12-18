"""Explicit recovery of a directed attempt whose reply was lost (#197, R1, R2 and R5).

Separate ``clo`` processes, a real Git project and the reference platform, which counts what it
really submitted and what it was really asked to look up. Expected bytes and identities come from
the project and the platform's documented rule. ``direct recover`` is provisional spelling.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from clo.adapters.base import PlatformAdapter
from clo.adapters.registry import load_adapter
from clo.core.directed import AdapterLoader, DirectedError
from clo.core.directed_recovery import recover
from clo.models.directed import Iteration
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest
from tests.directed_support import PLATFORM_DIR, Repo, World, blob, make_project, sha256
from tests.reference_platform.project import INPUT_BYTES, REQUEST, git
from tests.reference_platform.refplatform import PIPELINE, render_bytes

JOURNAL = ".reference-journal.json"
CREDENTIALS = {
    "REF_RUNNER_KEY": "runner-value",
    "REF_EVAL_KEY": "evaluator-value",
    "ANTHROPIC_API_KEY": "optimizer-credential",
}


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(*make_project(tmp_path))


def _lost(world: World, fault: str) -> tuple[dict, dict, str]:
    review, grant = world.authorized(REQUEST)
    died = world.cli.run(review, grant, "op-1", fault=fault)
    assert died.code != 0
    return review, grant, world.only_iteration()


def _journal(world: World, iteration: str) -> dict:
    return json.loads(world.scratch.journal(world.root, iteration).read_text())


def _checkout(repo: Repo) -> tuple[str, str, int]:
    return repo.head, repo.status, repo.worktrees


def _expected_render(world: World) -> bytes:
    tinted = blob(world.root, world.project.base, PIPELINE).replace(
        b'"strength": 0.0', b'"strength": 0.2'
    )
    return render_bytes(tinted, INPUT_BYTES)


class TestReadingStaysLocal:
    def test_show_list_and_replay_of_a_pending_attempt_query_and_submit_nothing(
        self, world: World
    ) -> None:
        review, grant, iteration = _lost(world, "die_after_ack")
        [job] = world.scratch.submissions()
        assert _journal(world, iteration) == {"token": job["token"], "job": job["job"]}
        recorded = Repo.capture(world.root)

        shown = world.cli.show(iteration).json()
        listed = json.loads(world.cli("direct", "list", "-o", "json").stdout)
        replay = world.cli.run(review, grant, "op-1").json()

        assert shown["outcome"] == replay["outcome"] == "uncertain"
        assert (shown["operation_id"], shown["parent"]["commit"]) == ("op-1", world.project.base)
        assert shown["attempts"][0]["attempt_id"] == job["token"]
        assert [(i["iteration_id"], i["outcome"]) for i in listed] == [(iteration, "uncertain")]
        assert replay == shown
        assert world.scratch.lookups() == []
        assert world.jobs() == 1
        assert Repo.capture(world.root) == recorded


class TestRecoverAKnownJob:
    def test_retains_the_platforms_outcome_under_the_same_identity_without_submitting(
        self, world: World
    ) -> None:
        review, grant, iteration = _lost(world, "die_after_ack")
        [job] = world.scratch.submissions()
        pending = world.cli.show(iteration).json()
        world.scratch.discard_temporary_storage(world.root)
        before = Repo.capture(world.root)

        recovered = world.cli.recover(iteration, extra_env=CREDENTIALS).json()

        [attempt] = recovered["attempts"]
        assert (recovered["iteration_id"], recovered["operation_id"]) == (iteration, "op-1")
        assert attempt["attempt_id"] == pending["attempts"][0]["attempt_id"] == job["token"]
        assert recovered["outcome"] == attempt["outcome"] == "succeeded"
        assert attempt["submissions"] == [
            {"replica": 0, "reference": job["job"], "state": "accepted"}
        ]
        assert [(s["replica"], s["value"]) for s in attempt["seeds"]] == [(0, 1234)]
        assert [o["replica"] for o in attempt["outputs"]] == [0]
        expected = _expected_render(world)
        [out] = [f for f in attempt["files"] if f["path"].endswith("out.txt")]
        assert (world.root / out["path"]).read_bytes() == expected
        assert out["sha256"] == sha256(expected)
        assert out["path"] == attempt["outputs"][0]["file"]
        assert {f["status"] for f in attempt["files"]} == {"verified"}
        assert world.jobs() == 1
        [lookup] = world.scratch.lookups()
        assert (lookup["job"], lookup["token"]) == (job["job"], job["token"])
        assert lookup["env"] == ["REF_RUNNER_KEY"]
        assert _checkout(before) == _checkout(Repo.capture(world.root))

        reopened = world.cli.show(iteration).json()
        replay = world.cli.run(review, grant, "op-1").json()
        world.cli.recover(iteration)
        assert reopened == replay == recovered
        assert world.cli.show(iteration).json() == recovered
        assert len(world.scratch.lookups()) == 1
        assert world.jobs() == 1

    def test_a_job_the_platform_never_acknowledged_stays_uncertain_and_is_not_looked_up(
        self, world: World
    ) -> None:
        _, _, iteration = _lost(world, "die_after_submit")
        [job] = world.scratch.submissions()
        assert "job" not in _journal(world, iteration)

        recovered = world.cli.recover(iteration).json()

        [attempt] = recovered["attempts"]
        assert recovered["outcome"] == attempt["outcome"] == "uncertain"
        assert attempt["attempt_id"] == job["token"]
        assert job["job"] not in json.dumps(recovered)
        assert all(s["state"] != "accepted" and s["reference"] is None for s in attempt["submissions"])
        assert any(f["path"].endswith(JOURNAL) and f["status"] == "verified" for f in attempt["files"])
        assert world.scratch.lookups() == []
        assert world.jobs() == 1
        assert world.cli.show(iteration).json() == recovered


def _remove_journal(world: World, iteration: str) -> None:
    world.scratch.journal(world.root, iteration).unlink()


def _journal_of_another_attempt(world: World, iteration: str) -> None:
    other = {"token": "iter-0000000000000000-attempt-001", "job": "job-0001"}
    world.scratch.journal(world.root, iteration).write_text(json.dumps(other))


def _nothing(_world: World, _iteration: str) -> None:
    return None


class TestRecoveryThatCannotEstablishTheJob:
    @pytest.mark.parametrize(
        ("damage", "fault", "lookups"),
        [
            pytest.param(_remove_journal, "", 0, id="journal_missing"),
            pytest.param(_journal_of_another_attempt, "", 0, id="journal_of_another_attempt"),
            pytest.param(_nothing, "lookup_unreachable", 1, id="platform_unreachable"),
        ],
    )
    def test_is_refused_and_keeps_the_uncertainty_without_submitting(
        self, world: World, damage: Callable[[World, str], None], fault: str, lookups: int
    ) -> None:
        _, _, iteration = _lost(world, "die_after_ack")
        pending = world.cli.show(iteration).json()
        damage(world, iteration)
        recorded = Repo.capture(world.root)

        refused = world.cli.recover(iteration, fault=fault)

        refused.refusal()
        assert len(world.scratch.lookups()) == lookups
        assert world.jobs() == 1
        assert Repo.capture(world.root) == recorded
        assert world.cli.show(iteration).json() == pending
        assert pending["outcome"] == "uncertain"


class TestReportsThatCannotBecomeSuccess:
    @pytest.mark.parametrize(
        ("fault", "outcome"),
        [
            pytest.param("lookup_conflict", "uncertain", id="two_jobs_for_one_attempt"),
            pytest.param("lookup_foreign", "failed", id="output_outside_the_attempt"),
            pytest.param("lookup_incomplete", "failed", id="slot_without_a_file"),
        ],
    )
    def test_is_retained_as_its_own_outcome_and_keeps_only_the_attempts_files(
        self, world: World, fault: str, outcome: str
    ) -> None:
        _, _, iteration = _lost(world, "die_after_ack")

        recovered = world.cli.recover(iteration, fault=fault).json()

        [attempt] = recovered["attempts"]
        leaf = f"clo/output/{iteration}/{attempt['attempt_id']}/"
        assert recovered["outcome"] == attempt["outcome"] == outcome
        assert attempt["files"]
        assert all(f["path"].startswith(leaf) for f in attempt["files"])
        assert world.jobs() == 1
        assert len(world.scratch.lookups()) == 1
        assert world.cli.show(iteration).json() == recovered


class TestConcurrentRecovery:
    """A second ``clo`` process settles the attempt while the first reader is part-way through."""

    @staticmethod
    def _reader(
        world: World,
        monkeypatch: pytest.MonkeyPatch,
        iteration: str,
        loader: AdapterLoader,
        fault: str = "lookup_failed",
    ) -> Iteration:
        monkeypatch.syspath_prepend(str(PLATFORM_DIR))
        for name, value in {
            "PYTHONPATH": str(PLATFORM_DIR),
            "REFERENCE_LEDGER": str(world.scratch.ledger),
            "REFERENCE_FAULT": fault,
            "REF_RUNNER_KEY": "runner-value",
        }.items():
            monkeypatch.setenv(name, value)
        return recover(world.root, iteration, loader)

    @staticmethod
    def _overlapped_by_second_process(
        world: World, monkeypatch: pytest.MonkeyPatch, iteration: str, settled: dict
    ) -> AdapterLoader:
        """A loader whose platform lookup starts only after a second ``clo`` process settled."""

        def load(manifest: Manifest) -> PlatformAdapter:
            adapter = load_adapter(manifest)
            lookup = adapter.recover  # type: ignore[attr-defined]  # the reference platform recovers

            def after_second_process(m: Manifest, config: ExecutionConfig) -> RunnerOutput:
                settled.update(world.cli.recover(iteration, extra_env=CREDENTIALS).json())
                return lookup(m, config)

            monkeypatch.setattr(adapter, "recover", after_second_process)
            return adapter

        return load

    def _assert_second_result_stands(
        self, world: World, iteration: str, settled: dict, returned: Iteration | None, lookups: int
    ) -> None:
        assert settled["outcome"] == "succeeded"
        assert returned is None or returned.model_dump(mode="json") == settled
        assert world.cli.show(iteration).json() == settled
        assert {f["status"] for f in settled["attempts"][0]["files"]} == {"verified"}
        [out] = [f for f in settled["attempts"][0]["files"] if f["path"].endswith("out.txt")]
        assert (world.root / out["path"]).read_bytes() == _expected_render(world)
        assert world.jobs() == 1
        assert len(world.scratch.lookups()) == lookups
        count = git(world.root, "rev-list", "--count", f"clo/directed/{iteration}")
        assert count == "2"

    def test_a_lookup_that_finishes_after_another_recovery_settled_returns_that_settlement(
        self, world: World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, _, iteration = _lost(world, "die_after_ack")
        settled: dict = {}
        overlapped = self._overlapped_by_second_process(world, monkeypatch, iteration, settled)

        returned = self._reader(world, monkeypatch, iteration, overlapped, fault="")

        self._assert_second_result_stands(world, iteration, settled, returned, lookups=2)

    def test_a_lookup_that_disagrees_with_the_settled_bytes_is_refused_and_changes_nothing(
        self, world: World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, _, iteration = _lost(world, "die_after_ack")
        settled: dict = {}
        overlapped = self._overlapped_by_second_process(world, monkeypatch, iteration, settled)

        with pytest.raises(DirectedError) as refused:
            self._reader(world, monkeypatch, iteration, overlapped)

        assert refused.value.code == "RECOVERY_REFUSED"
        self._assert_second_result_stands(world, iteration, settled, None, lookups=2)

    def test_a_reader_whose_platform_call_follows_a_settlement_leaves_its_files_alone(
        self, world: World, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, _, iteration = _lost(world, "die_after_ack")
        settled: dict = {}

        def second_process_first(manifest: Manifest) -> PlatformAdapter:
            settled.update(world.cli.recover(iteration, extra_env=CREDENTIALS).json())
            return load_adapter(manifest)

        returned = self._reader(world, monkeypatch, iteration, second_process_first)

        self._assert_second_result_stands(world, iteration, settled, returned, lookups=1)
