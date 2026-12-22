"""How ``clo run`` reports an execution that failed (R6, F1).

A failure fact separates infrastructure from candidate responsibility, and the result and exit
code follow the caller contract's error document: a halt exits 2, a candidate failure with no
output is an abandonment that exits 1, and output that survives is returned with a warning that
names who was responsible. A hook exception records only its type.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from clo.models.plugin import ExecutionRequest, ExecutionResult, FailureFact, OutputRecord
from tests.plugin_support import RecordingPlugin, document, error, make_project, ref, run

FIXTURES = Path(__file__).parent.parent / "docs" / "fixtures"
CANDIDATE_FACT = json.loads((FIXTURES / "plugin" / "failure-candidate.json").read_text())
INFRASTRUCTURE_FACT = json.loads((FIXTURES / "plugin" / "failure-infrastructure.json").read_text())


def _failing(*facts: dict[str, object]) -> type[RecordingPlugin]:
    class Failing(RecordingPlugin):
        def execute(self, request: ExecutionRequest) -> ExecutionResult:
            super().execute(request)
            return ExecutionResult(failures=[FailureFact.model_validate(f) for f in facts])

    return Failing


class ExecuteRaises(RecordingPlugin):
    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        super().execute(request)
        raise RuntimeError("do not leak")


class ObserveRaises(RecordingPlugin):
    def observe(self, request):  # type: ignore[no-untyped-def]
        super().observe(request)
        raise RuntimeError("do not leak")


class Partial(RecordingPlugin):
    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        usable = super().execute(request)
        return usable.model_copy(
            update={
                "failures": [
                    FailureFact(
                        responsibility="infrastructure",
                        kind="partial_output",
                        message="Two of three samples were not produced.",
                    )
                ]
            }
        )


def _escaping(path: str) -> type[RecordingPlugin]:
    class Escaping(RecordingPlugin):
        def execute(self, request: ExecutionRequest) -> ExecutionResult:
            usable = super().execute(request)
            output: OutputRecord = usable.outputs[0]
            bad = output.model_copy(update={"evidence": output.evidence.model_copy(update={"path": path})})
            return usable.model_copy(update={"outputs": [bad]})

    return Escaping


def _worktrees(project: Path) -> int:
    listing = subprocess.run(
        ["git", "worktree", "list", "--porcelain"], cwd=project, capture_output=True, text=True
    ).stdout
    return listing.count("worktree ")


def _project_for(tmp_path: Path, plugin: type) -> Path:
    """A project whose manifest names a plugin class built inside a test, exposed on this module."""
    name = f"Built{id(plugin)}"
    globals()[name] = plugin
    return make_project(tmp_path, f"{__name__}:{name}")


@pytest.mark.parametrize(
    ("fact", "code"),
    [
        ({**INFRASTRUCTURE_FACT}, "INFRASTRUCTURE_UNAVAILABLE"),
        ({**INFRASTRUCTURE_FACT, "kind": "authentication_failed"}, "AUTHENTICATION_FAILED"),
    ],
    ids=["service-unavailable", "authentication-failed"],
)
def test_an_infrastructure_failure_halts_and_is_never_a_candidate_failure(
    tmp_path: Path, fact: dict[str, object], code: str
) -> None:
    project = _project_for(tmp_path, _failing(fact))

    failure = error(run(project), 2)

    assert (failure["code"], failure["category"], failure["stage"]) == (code, "halt", "execution")
    assert failure["disposition"] == "halted"


def test_a_candidate_failure_with_no_output_is_an_abandonment_carrying_the_failure_facts(
    tmp_path: Path,
) -> None:
    project = _project_for(tmp_path, _failing(CANDIDATE_FACT))

    failure = error(run(project), 1)

    assert (failure["code"], failure["category"], failure["stage"]) == (
        "EXECUTION_FAILED",
        "abandonment",
        "execution",
    )
    assert failure["disposition"] == "abandoned"
    assert failure["details"] == {"failures": [CANDIDATE_FACT]}
    assert _worktrees(project) == 1


def test_infrastructure_decides_when_both_failures_leave_no_output(tmp_path: Path) -> None:
    project = _project_for(tmp_path, _failing(CANDIDATE_FACT, INFRASTRUCTURE_FACT))

    assert error(run(project), 2)["code"] == "INFRASTRUCTURE_UNAVAILABLE"


def test_output_that_survives_a_failure_is_returned_with_the_responsible_party_in_a_warning(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(Partial))

    result = document(run(project))

    assert len(result["outputs"]) == 1
    assert result["warnings"] == ["infrastructure: Two of three samples were not produced."]


@pytest.mark.parametrize(
    ("plugin", "stage"), [(ExecuteRaises, "execution"), (ObserveRaises, "observation")]
)
def test_a_hook_exception_is_an_infrastructure_failure_that_records_only_its_type(
    tmp_path: Path, plugin: type[RecordingPlugin], stage: str
) -> None:
    project = make_project(tmp_path, ref(plugin))

    done = run(project)

    failure = error(done, 2)
    assert (failure["code"], failure["category"], failure["stage"]) == (
        "INFRASTRUCTURE_UNAVAILABLE",
        "halt",
        stage,
    )
    assert "RuntimeError" in failure["message"]
    assert "do not leak" not in done.stderr
    assert _worktrees(project) == 1


@pytest.mark.parametrize("path", ["../../escape.txt", "/etc/escape.txt"])
def test_an_evidence_reference_that_escapes_the_evidence_directory_is_rejected(
    tmp_path: Path, path: str
) -> None:
    project = _project_for(tmp_path, _escaping(path))

    failure = error(run(project), 2)

    assert failure["code"] == "INFRASTRUCTURE_UNAVAILABLE"
