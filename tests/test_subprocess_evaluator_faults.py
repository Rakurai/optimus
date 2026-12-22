"""The built-in subprocess adapter reports every evaluator fault as ``EvaluatorFailure`` (R2).

Each test drives ``CLISubprocessAdapter.evaluate`` through a real throwaway evaluator script. A
fault is never returned as an empty or unjudged result.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.adapters import cli_subprocess
from clo.adapters.base_adapter import EvaluatorFailure
from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.evaluation import EvaluationResult, ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest

MANIFEST = Manifest.model_validate(
    {
        "id": "p",
        "name": "P",
        "runtime": {"type": "cli", "entrypoint": "python plugin/run.py"},
        "surface": [{"id": "s", "kind": "yaml_config", "path": "surfaces", "directory": True}],
    }
)


def _evaluate(tmp_path: Path, script: str | None) -> EvaluationResult:
    """Evaluate through a plugin whose evaluator is ``script``, or has none when ``None``."""
    (tmp_path / "clo").mkdir()
    if script is not None:
        (tmp_path / "clo" / "evaluator.py").write_text(script)
    config = ExecutionConfig(policy_path=tmp_path / "clo" / "policy.yaml", trace_dir=tmp_path)
    return CLISubprocessAdapter().evaluate(RunnerOutput(stdout="ran\n"), tmp_path, MANIFEST, config)


def test_an_evaluator_that_exits_nonzero_is_a_failure_naming_the_status(tmp_path: Path) -> None:
    script = (
        "import json, sys\n"
        "print(json.dumps({'aggregate_metrics': {'score': 1.0}}))\n"
        "sys.exit(3)\n"
    )
    with pytest.raises(EvaluatorFailure, match="status 3"):
        _evaluate(tmp_path, script)


def test_a_failure_is_never_reported_as_an_empty_or_unjudged_result(tmp_path: Path) -> None:
    """Even an evaluator that printed a valid result before failing yields no result."""
    script = "import sys\nprint('{}')\nsys.exit(1)\n"
    outcome: EvaluationResult | None = None
    with pytest.raises(EvaluatorFailure, match="status 1"):
        outcome = _evaluate(tmp_path, script)
    assert outcome is None


@pytest.mark.parametrize(
    "printed",
    [
        "this is not json",
        "",
        json.dumps({"aggregate_metrics": "not a mapping"}),
        json.dumps(["not", "a", "result"]),
    ],
    ids=["not-json", "empty", "wrong-shape", "not-an-object"],
)
def test_an_output_that_is_not_an_evaluation_result_is_a_failure(
    tmp_path: Path, printed: str
) -> None:
    script = f"print({printed!r})\n"
    with pytest.raises(EvaluatorFailure, match="no valid evaluation result"):
        _evaluate(tmp_path, script)


def test_a_missing_evaluator_script_is_a_failure(tmp_path: Path) -> None:
    with pytest.raises(EvaluatorFailure, match="missing"):
        _evaluate(tmp_path, None)


def test_an_evaluator_that_times_out_is_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli_subprocess, "_TIMEOUT_SECONDS", 1)
    with pytest.raises(EvaluatorFailure, match="timed out"):
        _evaluate(tmp_path, "import time\ntime.sleep(60)\n")
