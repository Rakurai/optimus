"""``clo run --at <revision>`` executes a recorded revision without touching the checkout (R1, R4, R5).

Each case drives the real command against the fake plugin of ``tests/plugin_support.py`` in a
repository built with a few commits. Expected values come from the caller contract and the
slice's requirements, not from the implementation.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from clo.models.plugin import ExecutionRequest, ExecutionResult, FailureFact
from tests.plugin_support import (
    OUTPUT_PATH,
    RecordingPlugin,
    clo,
    document,
    error,
    manifest,
    project_history,
    ref,
    run,
    write_output,
)


class Plugin(RecordingPlugin):
    pass


class Counting(RecordingPlugin):
    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        result = super().execute(request)
        number = self.calls.count("execute")
        return result.model_copy(update={"outputs": [write_output(request, f"run-{number}".encode())]})


class CandidateFails(RecordingPlugin):
    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        super().execute(request)
        return ExecutionResult(
            failures=[FailureFact(responsibility="candidate", kind="bad", message="no output")]
        )


class Probing(RecordingPlugin):
    """During its own execution it asks for a second run at the same revision and for status."""

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        self.seen["nested"] = clo(self.seen["project"], "run", "--at", self.seen["at"])
        self.seen["status"] = clo(self.seen["project"], "status")
        return super().execute(request)


def _git(project: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=project, check=True, capture_output=True, text=True
    ).stdout.strip()


def _three_revisions(tmp_path: Path, plugin: type = Plugin) -> tuple[Path, list[str]]:
    files = {"clo/manifest.json": manifest(ref(plugin))}
    return project_history(
        tmp_path,
        [{**files, "marker.txt": "one"}, {"marker.txt": "two"}, {"marker.txt": "three"}],
    )


@pytest.mark.parametrize("via", ["flag", "request"])
@pytest.mark.parametrize("spelling", ["sha", "ancestor", "tag"])
def test_at_runs_the_named_revision_and_reports_the_commit_executed(
    tmp_path: Path, via: str, spelling: str
) -> None:
    project, shas = _three_revisions(tmp_path)
    _git(project, "tag", "first", shas[0])
    name = {"sha": shas[0], "ancestor": "HEAD~2", "tag": "first"}[spelling]

    done = (
        clo(project, "run", "--at", name) if via == "flag" else run(project, {"at": name})
    )

    result = document(done)
    assert Plugin.seen["marker"] == "one"
    assert result["at"] == result["pinned_revision"] == shas[0]
    assert (result["operation"], result["disposition"]) == ("run", "succeeded")
    assert Plugin.calls == ["describe", "execute", "observe"]


def test_at_gives_the_plugin_a_detached_read_only_tree_never_the_operators_checkout(
    tmp_path: Path,
) -> None:
    project, shas = _three_revisions(tmp_path)

    document(run(project, {"at": shas[0]}))

    tree = Plugin.seen["execute"].project_dir
    assert tree.resolve() != project.resolve()
    assert not tree.resolve().is_relative_to(project.resolve() / "src")
    assert Plugin.seen["tree"] == {"has_manifest": True, "writable": False}
    assert not tree.exists()


def test_a_dirty_operator_checkout_does_not_refuse_an_at_run_and_stays_exactly_as_it_was(
    tmp_path: Path,
) -> None:
    project, shas = _three_revisions(tmp_path)
    (project / "marker.txt").write_text("edited by the operator")
    (project / "notes.txt").write_text("untracked")
    def state() -> tuple[str, ...]:
        return (
            _git(project, "status", "--porcelain"),
            _git(project, "rev-parse", "HEAD"),
            _git(project, "branch", "--show-current"),
            _git(project, "for-each-ref"),
            (project / "marker.txt").read_text(),
            (project / "notes.txt").read_text(),
        )

    before = state()

    result = document(run(project, {"at": shas[0]}))

    assert Plugin.seen["marker"] == "one"
    assert result["at"] == shas[0]
    assert state() == before


@pytest.mark.parametrize("revision", ["no-such-revision", "-x", "0" * 40])
def test_a_revision_that_does_not_resolve_is_refused_before_anything_is_written(
    tmp_path: Path, revision: str
) -> None:
    project, _ = _three_revisions(tmp_path)
    before = sorted(p.name for p in project.iterdir())

    failure = error(run(project, {"at": revision}), 1)

    assert (failure["code"], failure["category"], failure["stage"]) == (
        "REVISION_NOT_FOUND",
        "refusal",
        "project_state",
    )
    assert failure["disposition"] == "refused"
    assert Plugin.calls == []
    assert sorted(p.name for p in project.iterdir()) == before


def test_an_at_that_is_not_a_string_is_a_field_error_before_any_execution(tmp_path: Path) -> None:
    project, _ = _three_revisions(tmp_path)

    failure = error(run(project, {"at": 5}), 1)

    assert failure["code"] == "INVALID_REQUEST"
    (field_error,) = failure["details"]["errors"]
    assert (field_error["path"], field_error["code"]) == ("at", "FIELD_TYPE")
    assert "execute" not in Plugin.calls


def test_a_revision_with_no_manifest_is_refused_as_not_a_project_while_the_tip_runs(
    tmp_path: Path,
) -> None:
    project, shas = project_history(
        tmp_path,
        [{"README.md": "x\n"}, {"clo/manifest.json": manifest(ref(Plugin))}],
    )

    failure = error(run(project, {"at": shas[0]}), 1)

    assert (failure["code"], failure["category"], failure["stage"]) == (
        "NOT_A_PROJECT",
        "refusal",
        "project_state",
    )
    assert Plugin.calls == []
    document(run(project))


def test_a_revision_whose_manifest_names_no_plugin_is_refused_as_plugin_unavailable(
    tmp_path: Path,
) -> None:
    project, shas = project_history(
        tmp_path,
        [{"clo/manifest.json": manifest(None)}, {"clo/manifest.json": manifest(ref(Plugin))}],
    )

    failure = error(run(project, {"at": shas[0]}), 1)

    assert (failure["code"], failure["category"], failure["stage"]) == (
        "PLUGIN_UNAVAILABLE",
        "refusal",
        "project_state",
    )
    assert Plugin.calls == []
    document(run(project))


def test_the_plugin_is_taken_from_the_revisions_manifest_not_the_tips(tmp_path: Path) -> None:
    project, shas = project_history(
        tmp_path,
        [{"clo/manifest.json": manifest(ref(Plugin))}, {"clo/manifest.json": manifest(None)}],
    )

    document(run(project, {"at": shas[0]}))

    assert Plugin.calls == ["describe", "execute", "observe"]


@pytest.mark.parametrize(
    ("args", "key"), [(("--at", "HEAD~1"), "at"), (("--count", "2"), "count")]
)
def test_a_value_given_by_flag_and_in_the_request_is_refused(
    tmp_path: Path, args: tuple[str, str], key: str
) -> None:
    project, _ = _three_revisions(tmp_path)
    value: object = "HEAD~1" if key == "at" else 2

    failure = error(clo(project, "run", *args, request={key: value}), 1)

    assert failure["code"] == "INVALID_REQUEST"
    (field_error,) = failure["details"]["errors"]
    assert (field_error["path"], field_error["code"]) == (key, "FIELD_VALUE")
    assert "execute" not in Plugin.calls


def test_every_run_keeps_its_own_evidence_across_revisions_and_repeats(tmp_path: Path) -> None:
    project, shas = _three_revisions(tmp_path, Counting)

    first = document(run(project, {"at": shas[0]}))
    first_attempt = Counting.seen["execute"].evidence_dir
    second = document(run(project, {"at": shas[0]}))
    second_attempt = Counting.seen["execute"].evidence_dir
    third = document(run(project))
    third_attempt = Counting.seen["execute"].evidence_dir

    assert len({first_attempt, second_attempt, third_attempt}) == 3
    assert len({first["run_id"], second["run_id"], third["run_id"]}) == 3
    assert len({first["execution_id"], second["execution_id"], third["execution_id"]}) == 3
    assert (first_attempt / OUTPUT_PATH).read_bytes() == b"run-1"
    assert (second_attempt / OUTPUT_PATH).read_bytes() == b"run-2"
    assert (third_attempt / OUTPUT_PATH).read_bytes() == b"run-3"


def test_a_second_at_run_is_refused_while_one_runs_and_status_reports_the_first(
    tmp_path: Path,
) -> None:
    project, shas = _three_revisions(tmp_path, Probing)
    Probing.seen.update(project=project, at=shas[0])

    outer = document(run(project, {"at": shas[0]}))

    refusal = error(Probing.seen["nested"], 1)
    events_file = f"clo/output/{outer['run_id']}/events.jsonl"
    assert (refusal["code"], refusal["category"]) == ("RUN_IN_PROGRESS", "refusal")
    assert refusal["details"] == {
        "run_id": outer["run_id"],
        "kind": "run",
        "events_file": events_file,
    }
    status = document(Probing.seen["status"])
    assert (status["active"], status["kind"], status["run_id"]) == (True, "run", outer["run_id"])
    assert document(clo(project, "status"))["active"] is False


@pytest.mark.parametrize("plugin", [Plugin, CandidateFails], ids=["success", "failure"])
def test_the_revisions_worktree_is_removed_on_every_exit(
    tmp_path: Path, plugin: type[RecordingPlugin]
) -> None:
    project, shas = _three_revisions(tmp_path, plugin)

    done = run(project, {"at": shas[0]})

    assert done.exit_code == (0 if plugin is Plugin else 1)
    assert not plugin.seen["execute"].project_dir.exists()
    assert _git(project, "worktree", "list", "--porcelain").count("worktree ") == 1
    assert not any((project / ".clo-worktrees").glob("wt-*"))
