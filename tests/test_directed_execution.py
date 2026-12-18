"""One directed execution, from review through reopen, through the installed CLI.

A real local Git project, an offline reference platform that counts its own submissions, and a
new process for every command. Expected values come from the project's known bytes and the
reference platform's documented rule, never from Optimus's own output. The spelling of commands
and fields is provisional (see ``tests/directed_support.py``).
"""

from __future__ import annotations

import socket
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from tests.directed_support import Cli, Repo, Scratch, blob, grant_for, make_project, sha256
from tests.reference_platform.project import (
    INPUT_BYTES,
    OTHER_REQUEST,
    REQUEST,
    ReferenceProject,
    git,
)
from tests.reference_platform.refplatform import BINDINGS, PIPELINE, render_bytes

UNTINTED, TINTED = b'"strength": 0.0', b'"strength": 0.2'
SEARCH_BRANCHES = "refs/heads/clo/experiments/"


@dataclass
class World:
    project: ReferenceProject
    scratch: Scratch
    cli: Cli

    @property
    def root(self) -> Path:
        return self.project.root

    def authorized(self) -> tuple[dict, dict]:
        review = self.cli.review(REQUEST).json()
        return review, grant_for(review)

    def jobs(self) -> int:
        return len(self.scratch.submissions())


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(*make_project(tmp_path))


def _status(document: dict, name: str) -> str:
    return next(f["status"] for f in document["attempts"][-1]["files"] if f["path"].endswith(name))


class TestReview:
    def test_shows_the_exact_change_on_the_older_base_and_runs_nothing(self, world: World) -> None:
        before = Repo.capture(world.root)

        review = world.cli.review(REQUEST).json()

        base_bytes = blob(world.root, world.project.base, PIPELINE)
        assert review["base"]["commit"] == world.project.base != world.project.tip
        assert review["project_head"] == world.project.tip
        assert review["request"] == REQUEST
        [changed] = review["difference"]["files"]
        assert changed["path"] == PIPELINE
        assert changed["before_sha256"] == sha256(base_bytes)
        assert changed["after_sha256"] == sha256(base_bytes.replace(UNTINTED, TINTED))
        edits = [
            line
            for line in review["difference"]["diff"].splitlines()
            if line[:1] in "+-" and line[:3] not in ("+++", "---")
        ]
        assert sorted(edits) == ['+      "strength": 0.2', '-      "strength": 0.0']
        protected = {item["path"]: item["sha256"] for item in review["protected"]}
        assert protected[BINDINGS] == sha256(blob(world.root, world.project.base, BINDINGS))
        assert PIPELINE not in protected
        assert review["inputs"] == [
            {"slot": "source", "path": "inputs/source.txt", "sha256": sha256(INPUT_BYTES)}
        ]
        assert review["settings"] == {"sampler.cfg": 7.0, "sampler.steps": 20, "tint.strength": 0.2}
        assert review["seed"] == {"sampler.seed": 1234}
        assert review["scope"]["allowed_paths"] == [PIPELINE]
        assert review["blockers"] == []
        assert review["expected_work"] == {"submissions": 1, "replicas": 1, "outputs": 1}
        assert world.jobs() == 0
        assert not (world.root / "clo" / "output").exists()
        assert Repo.capture(world.root) == before

    def test_blocks_an_edit_outside_scope_the_platform_itself_accepts(self, world: World) -> None:
        review = world.cli.review(REQUEST, fault="widen_scope").json()

        assert world.scratch.validations() >= 1
        [blocker] = review["blockers"]
        assert BINDINGS in blocker["message"]
        assert {f["path"] for f in review["difference"]["files"]} == {PIPELINE, BINDINGS}
        assert world.jobs() == 0

    def test_names_the_pinned_control_and_neither_prepares_nor_submits(self, world: World) -> None:
        review = world.cli.review(REQUEST, fault="pinned_control").json()

        [blocker] = review["blockers"]
        assert blocker["code"] == "control_pinned"
        assert "tint.strength" in blocker["message"] and "pinned" in blocker["message"]
        assert review["difference"]["files"] == []
        assert world.scratch.validations() == 0
        refused = world.cli.run(review, grant_for(review), "op-pinned", fault="pinned_control")
        assert "tint.strength" in str(refused.refusal()["message"])
        assert world.jobs() == 0


def _head_moves(world: World, *_: dict) -> None:
    git(world.root, "commit", "--quiet", "--allow-empty", "-m", "head moves after review")


def _replace_input(world: World, *_: dict) -> None:
    (world.root / "inputs" / "source.txt").write_bytes(b"same name, different bytes\n")


def _other_base(world: World, _review: dict, grant: dict) -> None:
    grant["base_commit"] = world.project.tip


def _widen_scope(_world: World, _review: dict, grant: dict) -> None:
    grant["allowed_paths"].append(BINDINGS)


def _widen_budget(_world: World, _review: dict, grant: dict) -> None:
    grant["budget"]["submissions"] = 2


def _tamper_with_request(_world: World, review: dict, _grant: dict) -> None:
    review["request"] = OTHER_REQUEST


def _swap_candidate(world: World, review: dict, _grant: dict) -> None:
    review.update(world.cli.review(OTHER_REQUEST).json())


def _nothing(*_: object) -> None:
    return None


Mutation = Callable[..., None]


class TestAuthorize:
    @pytest.mark.parametrize(
        ("mutate", "review_fault", "run_fault"),
        [
            pytest.param(_other_base, "", "", id="base_changed"),
            pytest.param(_head_moves, "", "", id="head_moved"),
            pytest.param(_replace_input, "", "", id="input_replaced"),
            pytest.param(_tamper_with_request, "", "", id="request_changed_in_review"),
            pytest.param(_swap_candidate, "", "", id="candidate_not_the_granted_one"),
            pytest.param(_widen_scope, "", "", id="scope_widened"),
            pytest.param(_widen_budget, "", "", id="budget_widened"),
            pytest.param(_nothing, "", "resource_blocked", id="resource_blocked"),
            pytest.param(_nothing, "widen_scope", "widen_scope", id="candidate_blocked"),
        ],
    )
    def test_refuses_with_zero_submissions(
        self, world: World, mutate: Mutation, review_fault: str, run_fault: str
    ) -> None:
        review = world.cli.review(REQUEST, fault=review_fault).json()
        grant = grant_for(review)
        mutate(world, review, grant)
        before = Repo.capture(world.root)

        done = world.cli.run(review, grant, "op-refused", fault=run_fault)

        done.refusal()
        assert world.jobs() == 0
        assert before.undisturbed_by(Repo.capture(world.root))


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
        assert job["retained_at_submit"] is True
        assert ran["outcome"] == attempt["outcome"] == "succeeded"
        assert attempt["submissions"] == [
            {"replica": 0, "reference": job["job"], "state": "accepted"}
        ]
        assert ran["parent"]["commit"] == world.project.base
        assert ran["reviewed_settings"] == review["settings"]
        assert ran["reviewed_seed"] == review["seed"]
        edited = blob(world.root, world.project.base, PIPELINE).replace(UNTINTED, TINTED)
        expected = render_bytes(edited, INPUT_BYTES)
        [out] = [f for f in attempt["files"] if f["path"].endswith("out.txt")]
        assert (world.root / out["path"]).read_bytes() == expected
        assert out["sha256"] == sha256(expected)
        assert {f["status"] for f in attempt["files"]} == {"verified"}
        assert before.undisturbed_by(Repo.capture(world.root))

    def test_needs_no_credentials_model_endpoint_scoring_or_search_branch(
        self, world: World
    ) -> None:
        with socket.socket() as endpoint:
            endpoint.bind(("127.0.0.1", 0))
            endpoint.listen()
            endpoint.setblocking(False)
            env = {"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{endpoint.getsockname()[1]}"}
            review = world.cli.review(REQUEST, extra_env=env).json()

            ran = world.cli.run(review, grant_for(review), "op-1", extra_env=env).json()

            with pytest.raises(BlockingIOError):
                endpoint.accept()
        assert ran["outcome"] == "succeeded"
        assert world.jobs() == 1
        assert not [ref for ref in Repo.capture(world.root).refs if ref.startswith(SEARCH_BRANCHES)]

    def test_keeps_failed_partial_output_and_never_infers_success_from_files(
        self, world: World
    ) -> None:
        review, grant = world.authorized()

        ran = world.cli.run(review, grant, "op-failed", fault="fail_with_partial").json()

        [attempt] = ran["attempts"]
        assert ran["outcome"] == attempt["outcome"] == "failed"
        assert world.jobs() == 1
        [out] = [f for f in attempt["files"] if f["path"].endswith("out.txt")]
        partial = (world.root / out["path"]).read_bytes()
        assert partial.startswith(b"partial")
        assert (out["sha256"], out["status"]) == (sha256(partial), "verified")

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
        assert world.jobs() == 1
        assert Repo.capture(world.root) == recorded

    def test_replay_after_a_lost_acknowledgement_stays_uncertain_and_never_resubmits(
        self, world: World
    ) -> None:
        review, grant = world.authorized()

        died = world.cli.run(review, grant, "op-1", fault="die_after_submit")

        assert died.code != 0
        [job] = world.scratch.submissions()
        assert job["retained_at_submit"] is True
        recorded = Repo.capture(world.root)

        replay = world.cli.run(review, grant, "op-1").json()

        [attempt] = replay["attempts"]
        assert attempt["attempt_id"] == job["token"]
        assert replay["outcome"] == attempt["outcome"] == "uncertain"
        assert attempt["files"] == []
        assert world.jobs() == 1
        assert Repo.capture(world.root) == recorded
        assert world.cli.show(replay["iteration_id"]).json()["outcome"] == "uncertain"

    @pytest.mark.parametrize("fault", ["", "die_after_submit"], ids=["recorded", "uncertain"])
    def test_refuses_a_different_request_under_the_same_operation_id(
        self, world: World, fault: str
    ) -> None:
        review, grant = world.authorized()
        world.cli.run(review, grant, "op-1", fault=fault)
        other = world.cli.review(OTHER_REQUEST).json()
        recorded = Repo.capture(world.root)

        done = world.cli.run(other, grant_for(other), "op-1")

        done.refusal()
        assert world.jobs() == 1
        assert Repo.capture(world.root) == recorded
        assert world.cli.run(review, grant, "op-1").json()["requested"] == REQUEST
        assert world.jobs() == 1


class TestReopen:
    def test_finds_the_iteration_in_a_new_process_after_storage_and_checkout_move_on(
        self, world: World
    ) -> None:
        review, grant = world.authorized()
        ran = world.cli.run(review, grant, "op-s").json()
        other = world.cli.review(OTHER_REQUEST).json()
        failed = world.cli.run(other, grant_for(other), "op-f", fault="fail_with_partial").json()
        world.scratch.discard_temporary_storage(world.root)
        (world.root / "NOTES.md").write_text("working copy advances\n")
        git(world.root, "commit", "--quiet", "-am", "advance")
        (world.root / PIPELINE).write_text("uncommitted local edit\n")
        recorded = Repo.capture(world.root)
        jobs = world.jobs()

        opened = world.cli.show(ran["iteration_id"]).json()

        assert opened["iteration_id"] == ran["iteration_id"]
        assert opened["operation_id"] == "op-s"
        assert opened["parent"]["commit"] == world.project.base
        assert opened["requested"] == REQUEST
        assert opened["actual"] == review["difference"]
        assert opened["reviewed_settings"] == review["settings"]
        assert opened["reviewed_seed"] == review["seed"]
        assert opened["attempts"] == ran["attempts"]
        assert {f["status"] for f in opened["attempts"][0]["files"]} == {"verified"}
        reopened_failure = world.cli.show(failed["iteration_id"]).json()
        assert reopened_failure["outcome"] == "failed"
        assert reopened_failure["requested"] == OTHER_REQUEST
        assert reopened_failure["parent"]["commit"] == world.project.base
        assert world.jobs() == jobs
        assert Repo.capture(world.root) == recorded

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

        damaged = world.cli.show(ran["iteration_id"]).json()

        assert _status(damaged, "out.txt") == "missing"
        assert _status(damaged, "settings.json") == "changed"
        assert _status(damaged, "trace.txt") == "verified"
        assert damaged["outcome"] == "succeeded"
        for document in (intact, damaged):
            for file in document["attempts"][0]["files"]:
                file.pop("status")
        assert damaged == intact
        assert world.jobs() == 1
        assert Repo.capture(world.root) == recorded
