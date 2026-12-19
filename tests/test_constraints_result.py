"""The evaluation result an adapter returns carries constraints and an evidence reference (R1, R8).

The result is read through the command-line adapter's ``evaluate``, the seam a program's
evaluator script reaches the loop by.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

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


def _evaluate(tmp_path: Path, printed: dict[str, object]) -> EvaluationResult:
    (tmp_path / "clo").mkdir()
    (tmp_path / "clo" / "runner.py").write_text("print('ran')\n")
    (tmp_path / "clo" / "evaluator.py").write_text(f"print({json.dumps(json.dumps(printed))})\n")
    config = ExecutionConfig(policy_path=tmp_path / "clo" / "policy.yaml", trace_dir=tmp_path)
    return CLISubprocessAdapter().evaluate(RunnerOutput(stdout="ran\n"), tmp_path, MANIFEST, config)


class TestNothingAddedHoldsProse:
    """R8: statuses are a closed set and names and references are single-line identifiers."""

    @pytest.mark.parametrize(
        "constraints",
        [
            {"quality": "mostly fine"},
            {"line\nbreak": "passed"},
            {"a=b": "passed"},
        ],
    )
    def test_a_constraint_that_is_not_a_name_with_a_status_is_a_broken_evaluation(
        self, tmp_path: Path, constraints: dict[str, object]
    ) -> None:
        with pytest.raises(EvaluatorFailure):
            _evaluate(tmp_path, {"aggregate_metrics": {"score": 0.9}, "constraints": constraints})

