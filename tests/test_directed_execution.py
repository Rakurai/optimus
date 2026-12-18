"""One directed execution, from review through reopen, through the installed CLI.

A real local Git project, an offline reference platform that counts its own submissions, and a
new process for every command. Expected values come from the project's known bytes and the
reference platform's documented rules, never from Optimus's own output. The spelling of commands
and fields is provisional (see ``tests/directed_support.py``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.directed_support import (
    REFUSALS,
    Case,
    Cli,
    Repo,
    Scratch,
    blob,
    expected_render,
    grant_for,
    make_project,
    sha256,
)
from tests.reference_platform.project import (
    INPUT_BYTES,
    OTHER_REQUEST,
    REQUEST,
    ReferenceProject,
    git,
)

PIPELINE = "workflow/pipeline.json"
BINDINGS = "workflow/bindings.json"
TINT = {b'"strength": 0.0': b'"strength": 0.2'}


@dataclass
class World:
    project: ReferenceProject
    scratch: Scratch
    cli: Cli

    @property
    def root(self) -> Path:
        return self.project.root

    def authorized(self, request: dict[str, object] = REQUEST) -> tuple[dict, dict]:
        review = self.cli.review(request).json()
        return review, grant_for(review)


@pytest.fixture
def world(tmp_path: Path) -> World:
    project, scratch, cli = make_project(tmp_path)
    return World(project, scratch, cli)


def _file_status(document: dict, name: str) -> str:
    files = document["attempts"][-1]["files"]
    return next(f["status"] for f in files if f["path"].endswith(name))


class TestReview:
    def test_shows_the_exact_change_on_the_older_base_and_runs_nothing(self, world: World) -> None:
        before = Repo.capture(world.root)

        review = world.cli.review(REQUEST).json()

        assert review["base"]["commit"] == world.project.base
        assert review["project_head"] == world.project.tip
        assert review["request"] == REQUEST
        base_bytes = blob(world.root, world.project.base, PIPELINE)
        [changed] = review["difference"]["files"]
        assert changed["path"] == PIPELINE
        assert changed["before_sha256"] == sha256(base_bytes)
        assert changed["after_sha256"] == sha256(base_bytes.replace(*next(iter(TINT.items()))))
        edits = [
            line
            for line in review["difference"]["diff"].splitlines()
            if line[:1] in "+-" and line[:3] not in ("+++", "---")
        ]
        assert sorted(edits) == [
            '+      "strength": 0.2',
            '-      "strength": 0.0',
        ]
        protected = {item["path"]: item["sha256"] for item in review["protected"]}
        assert protected[BINDINGS] == sha256(blob(world.root, world.project.base, BINDINGS))
        assert PIPELINE not in protected
        assert review["inputs"] == [
            {"slot": "source", "path": "inputs/source.txt", "sha256": sha256(INPUT_BYTES)}
        ]
        assert review["settings"] == {"sampler.cfg": 7.0, "sampler.steps": 20, "tint.strength": 0.2}
        assert review["seed"] == {"policy": "fixed", "value": 1234}
        assert review["scope"]["allowed_paths"] == [PIPELINE]
        assert review["blockers"] == []
        assert review["expected_work"] == {"submissions": 1, "replicas": 1, "outputs": 1}
        assert world.scratch.submissions() == []
        assert not (world.root / "clo" / "output").exists()
        after = Repo.capture(world.root)
        assert after.refs == before.refs
        assert before.undisturbed_by(after)
        assert after.worktrees == 1

    def test_blocks_an_edit_outside_scope_the_platform_itself_accepts(self, world: World) -> None:
        review = world.cli.review(REQUEST, fault="widen_scope").json()

        assert world.scratch.validations() >= 1
        [blocker] = review["blockers"]
        assert blocker["code"] == "out_of_scope"
        assert BINDINGS in blocker["message"]
        assert {f["path"] for f in review["difference"]["files"]} == {PIPELINE, BINDINGS}
        assert world.scratch.submissions() == []


def _head_moves(project: ReferenceProject) -> None:
    git(project.root, "commit", "--quiet", "--allow-empty", "-m", "head moves after review")


def _replace_input(project: ReferenceProject) -> None:
    (project.root / "inputs" / "source.txt").write_bytes(b"same name, different bytes\n")


def _widen_scope(grant: dict, _project: ReferenceProject) -> None:
    grant["allowed_paths"].append(BINDINGS)


def _widen_budget(grant: dict, _project: ReferenceProject) -> None:
    grant["budget"]["submissions"] = 2


def _other_base(grant: dict, project: ReferenceProject) -> None:
    grant["base_commit"] = project.tip


def _changed_proposal(review: dict) -> None:
    review["request"] = OTHER_REQUEST


CASES = {
    "base_changed": Case("base_changed", edit_grant=_other_base),
    "head_moved": Case("head_moved", before_run=_head_moves),
    "candidate_changed": Case("candidate_changed", edit_review=_changed_proposal),
    "input_replaced": Case("input_replaced", before_run=_replace_input),
    "scope_widened": Case("grant_widened", edit_grant=_widen_scope),
    "budget_widened": Case("grant_widened", edit_grant=_widen_budget),
    "resource_blocked": Case("resource_blocked", run_fault="resource_blocked"),
    "candidate_blocked": Case(
        "candidate_blocked", review_fault="widen_scope", run_fault="widen_scope"
    ),
}


class TestAuthorize:
    @pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
    def test_refuses_with_zero_submissions(self, world: World, case: Case) -> None:
        review = world.cli.review(REQUEST, fault=case.review_fault).json()
        grant = grant_for(review)
        case.edit_grant(grant, world.project)
        case.edit_review(review)
        case.before_run(world.project)
        before = Repo.capture(world.root)

        done = world.cli.run(review, grant, "op-refused", fault=case.run_fault)

        assert done.error_code() == REFUSALS[case.refusal]
        assert world.scratch.submissions() == []
        assert world.scratch.validations() >= 1
        after = Repo.capture(world.root)
        assert before.undisturbed_by(after)
        assert after.worktrees == 1


class TestRunOnce:
    def test_executes_the_reviewed_content_once_under_retained_identity(self, world: World) -> None:
        review, grant = world.authorized()
        before = Repo.capture(world.root)

        ran = world.cli.run(review, grant, "op-1").json()

        [attempt] = ran["attempts"]
        assert ran["operation_id"] == "op-1"
        assert ran["iteration_id"] not in ("op-1", attempt["attempt_id"])
        [job] = world.scratch.submissions()
        assert job["token"] == attempt["attempt_id"]
        assert job["durable_at_submit"] is True
        assert ran["outcome"] == attempt["outcome"] == "succeeded"
        assert attempt["submissions"] == [
            {"replica": 0, "reference": job["job"], "state": "accepted"}
        ]
        assert ran["parent"]["commit"] == world.project.base
        assert ran["settings"] == review["settings"]
        assert ran["seed"] == review["seed"]
        rendered = {f["path"]: f for f in attempt["files"]}
        [out] = [f for path, f in rendered.items() if path.endswith("out.txt")]
        expected = expected_render(blob(world.root, world.project.base, PIPELINE), TINT, INPUT_BYTES)
        assert (world.root / out["path"]).read_bytes() == expected
        assert out["sha256"] == sha256(expected)
        assert {f["status"] for f in attempt["files"]} == {"verified"}
        after = Repo.capture(world.root)
        assert before.undisturbed_by(after)
        assert not [ref for ref in after.refs if "experiments" in ref]
        assert list(world.root.rglob("audit.jsonl")) == []

    def test_keeps_failed_partial_output_and_never_infers_success_from_files(
        self, world: World
    ) -> None:
        review, grant = world.authorized()

        ran = world.cli.run(review, grant, "op-failed", fault="fail_with_partial").json()

        [attempt] = ran["attempts"]
        assert ran["outcome"] == attempt["outcome"] == "failed"
        assert len(world.scratch.submissions()) == 1
        [out] = [f for f in attempt["files"] if f["path"].endswith("out.txt")]
        partial = (world.root / out["path"]).read_bytes()
        assert partial.startswith(b"partial")
        assert out["sha256"] == sha256(partial)
        assert out["status"] == "verified"

    def test_replay_after_a_lost_reply_recovers_without_a_second_submission(
        self, world: World
    ) -> None:
        review, grant = world.authorized()
        first = world.cli.run(review, grant, "op-1").json()
        recorded = Repo.capture(world.root)

        replay = world.cli.run(review, grant, "op-1").json()

        assert replay["iteration_id"] == first["iteration_id"]
        assert replay["attempts"] == first["attempts"]
        assert replay["outcome"] == "succeeded"
        assert len(world.scratch.submissions()) == 1
        assert Repo.capture(world.root).refs == recorded.refs

    def test_replay_after_a_lost_acknowledgement_stays_uncertain_and_never_resubmits(
        self, world: World
    ) -> None:
        review, grant = world.authorized()

        died = world.cli.run(review, grant, "op-1", fault="die_after_submit")

        assert died.code != 0
        [job] = world.scratch.submissions()
        assert job["durable_at_submit"] is True
        recorded = Repo.capture(world.root)

        replay = world.cli.run(review, grant, "op-1").json()

        [attempt] = replay["attempts"]
        assert attempt["attempt_id"] == job["token"]
        assert replay["outcome"] == attempt["outcome"] == "uncertain"
        assert attempt["files"] == []
        assert len(world.scratch.submissions()) == 1
        assert Repo.capture(world.root).refs == recorded.refs
        assert world.cli.show(replay["iteration_id"]).json()["outcome"] == "uncertain"


def _strip_file_state(document: dict) -> dict:
    stripped = json.loads(json.dumps(document))
    for attempt in stripped["attempts"]:
        for file in attempt["files"]:
            file.pop("status")
    return stripped


class TestReopen:
    def test_finds_the_iteration_in_a_new_process_after_storage_and_checkout_move_on(
        self, world: World
    ) -> None:
        review, grant = world.authorized()
        ran = world.cli.run(review, grant, "op-s").json()
        other_review = world.cli.review(OTHER_REQUEST).json()
        failed = world.cli.run(other_review, grant_for(other_review), "op-f", fault="fail_with_partial")
        failed_id = failed.json()["iteration_id"]
        world.scratch.discard_temporary_storage(world.root)
        (world.root / "NOTES.md").write_text("working copy advances\n")
        git(world.root, "commit", "--quiet", "-am", "advance")
        (world.root / PIPELINE).write_text("uncommitted local edit\n")
        recorded = Repo.capture(world.root)
        jobs = len(world.scratch.submissions())

        opened = world.cli.show(ran["iteration_id"]).json()

        assert opened["iteration_id"] == ran["iteration_id"]
        assert opened["operation_id"] == "op-s"
        assert opened["parent"]["commit"] == world.project.base
        assert opened["requested"] == REQUEST
        assert [f["path"] for f in opened["actual"]["files"]] == [PIPELINE]
        assert opened["actual"] == {
            "files": review["difference"]["files"],
            "diff": review["difference"]["diff"],
        }
        assert opened["settings"] == review["settings"]
        assert opened["seed"] == review["seed"]
        assert opened["attempts"] == ran["attempts"]
        assert {f["status"] for f in opened["attempts"][0]["files"]} == {"verified"}
        reopened_failure = world.cli.show(failed_id).json()
        assert reopened_failure["outcome"] == "failed"
        assert reopened_failure["requested"] == OTHER_REQUEST
        assert reopened_failure["parent"]["commit"] == world.project.base
        assert len(world.scratch.submissions()) == jobs
        assert Repo.capture(world.root).refs == recorded.refs

    def test_reports_missing_or_changed_media_without_losing_the_record(
        self, world: World
    ) -> None:
        review, grant = world.authorized()
        ran = world.cli.run(review, grant, "op-1").json()
        intact = world.cli.show(ran["iteration_id"]).json()
        files = {Path(f["path"]).name: world.root / f["path"] for f in intact["attempts"][0]["files"]}
        files["out.txt"].unlink()
        files["settings.json"].write_bytes(b"replaced bytes\n")
        recorded = Repo.capture(world.root)
        jobs = len(world.scratch.submissions())

        damaged = world.cli.show(ran["iteration_id"]).json()

        assert _file_status(damaged, "out.txt") == "missing"
        assert _file_status(damaged, "settings.json") == "changed"
        assert _file_status(damaged, "trace.txt") == "verified"
        assert damaged["outcome"] == "succeeded"
        assert _strip_file_state(damaged) == _strip_file_state(intact)
        assert len(world.scratch.submissions()) == jobs
        assert Repo.capture(world.root).refs == recorded.refs
