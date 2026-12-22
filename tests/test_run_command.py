"""``clo run`` on the current tree of a project whose plugin implements ``DomainPlugin`` (O4, G2).

Each case drives the real command in process against the fake plugin of ``tests/plugin_support.py``
and reads the result document, the repository and the evidence directory. Expected values come from
the caller contract and its fixtures, not from the implementation.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from clo.models.plugin import (
    DomainDescription,
    EnvironmentDeclaration,
    ExecutionRequest,
    ExecutionResult,
    Identity,
)

from tests.git_helpers import get_head_sha
from tests.plugin_support import (
    HELLO_DIGEST,
    OUTPUT_PATH,
    RecordingPlugin,
    document,
    make_project,
    ref,
    run,
    write_output,
)

RUBRIC_FIXTURE = Path(__file__).parent.parent / "docs" / "fixtures" / "caller" / "rubric.json"


class Plugin(RecordingPlugin):
    pass


class Counting(RecordingPlugin):
    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        result = super().execute(request)
        number = self.calls.count("execute")
        return result.model_copy(update={"outputs": [write_output(request, f"run-{number}".encode())]})


class Declaring(RecordingPlugin):
    description = DomainDescription(
        identity=Identity(plugin="fake-plugin", revision="r1"),
        surface=["src"],
        row_kinds=[],
        environment=[
            EnvironmentDeclaration(name="EXEC_ONLY", required=False, hooks=["execute"], secret=True),
            EnvironmentDeclaration(name="OBS_ONLY", required=False, hooks=["observe"], secret=False),
        ],
    )


def _git(project: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=project, check=True, capture_output=True, text=True
    ).stdout


def test_run_describes_first_then_executes_and_observes_once_under_an_empty_rubric(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(Plugin))

    document(run(project))

    assert Plugin.calls == ["describe", "execute", "observe"]
    executed, observed = Plugin.seen["execute"], Plugin.seen["observe"]
    assert (executed.count, executed.first_sample_index, executed.rubric) == (1, 1, [])
    assert observed.questions == []
    assert observed.request.rubric == []


def test_the_result_has_the_caller_contract_keys_and_the_plugins_outputs(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))
    head = get_head_sha(cwd=project)

    result = document(run(project))

    assert set(result) == {
        "operation", "run_id", "disposition", "pinned_revision", "at", "execution_id",
        "batch_id", "counts", "outputs", "observations", "summaries", "warnings",
    }  # fmt: skip
    assert (result["operation"], result["disposition"]) == ("run", "succeeded")
    assert result["at"] == result["pinned_revision"] == head
    assert result["counts"] == {
        "samples_requested": 1,
        "samples_actual": 1,
        "attempts": 1,
        "completed": 1,
        "abandoned": 0,
    }
    assert result["outputs"] == [
        {
            "output_id": "output-1",
            "sample_id": "sample-1",
            "media_type": "text/plain",
            "evidence": {"path": OUTPUT_PATH, "media_type": "text/plain", "digest": HELLO_DIGEST},
        }
    ]
    assert (result["observations"], result["summaries"], result["warnings"]) == ([], [], [])
    assert all(result[key] for key in ("run_id", "execution_id", "batch_id"))


def test_the_outputs_land_under_the_attempts_evidence_directory_outside_git(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(Plugin))

    result = document(run(project))

    attempt = Plugin.seen["execute"].evidence_dir.resolve()
    assert attempt.parent == (project / "clo" / "output" / result["run_id"] / "evidence").resolve()
    assert (attempt / OUTPUT_PATH).read_bytes() == b"hello"
    assert _git(project, "status", "--porcelain") == ""


def test_the_plugin_runs_on_a_detached_read_only_copy_that_is_removed_afterwards(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(Plugin))

    document(run(project))

    tree = Plugin.seen["execute"].project_dir
    assert tree.resolve() != project.resolve()
    assert Plugin.seen["tree"] == {"has_manifest": True, "writable": False}
    assert not tree.exists()
    assert _git(project, "worktree", "list", "--porcelain").count("worktree ") == 1


def test_run_creates_no_branch_or_commit_and_leaves_the_checkout_unchanged(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))
    before = (_git(project, "for-each-ref"), _git(project, "rev-list", "--all"))

    document(run(project))

    assert (_git(project, "for-each-ref"), _git(project, "rev-list", "--all")) == before
    assert _git(project, "status", "--porcelain") == ""


def test_a_second_run_never_overwrites_the_first_runs_evidence(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Counting))

    first = document(run(project))
    first_attempt = Counting.seen["execute"].evidence_dir
    second = document(run(project))
    second_attempt = Counting.seen["execute"].evidence_dir

    assert first_attempt != second_attempt
    assert len({first["run_id"], second["run_id"]}) == 2
    assert len({first["execution_id"], second["execution_id"]}) == 2
    assert len({first["batch_id"], second["batch_id"]}) == 2
    assert (first_attempt / OUTPUT_PATH).read_bytes() == b"run-1"
    assert (second_attempt / OUTPUT_PATH).read_bytes() == b"run-2"


def test_a_rubric_in_the_project_is_not_observed_and_the_result_says_so(tmp_path: Path) -> None:
    project = make_project(
        tmp_path, ref(Plugin), files={"clo/rubric.json": RUBRIC_FIXTURE.read_text()}
    )
    assert json.loads(RUBRIC_FIXTURE.read_text())["questions"]

    result = document(run(project))

    assert Plugin.seen["observe"].questions == []
    assert [w for w in result["warnings"] if "rubric" in w.lower()]


def test_a_hook_receives_only_the_variables_declared_for_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EXEC_ONLY", "s3cret-value")
    monkeypatch.setenv("OBS_ONLY", "visible")
    monkeypatch.setenv("UNDECLARED", "nope")
    project = make_project(tmp_path, ref(Declaring))

    done = run(project)

    assert done.exit_code == 0, done.stderr
    assert Declaring.seen["execute"].environment == {"EXEC_ONLY": "s3cret-value"}
    assert Declaring.seen["observe"].environment == {"OBS_ONLY": "visible"}
    assert "s3cret-value" not in done.stdout + done.stderr
