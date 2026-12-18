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
        "evaluation": {"evaluator": "clo/evaluator.py"},
        "surface": [{"id": "s", "kind": "yaml_config", "path": "surfaces", "directory": True}],
    }
)


def _evaluate(tmp_path: Path, printed: dict[str, object]) -> EvaluationResult:
    (tmp_path / "clo").mkdir()
    (tmp_path / "clo" / "runner.py").write_text("print('ran')\n")
    (tmp_path / "clo" / "evaluator.py").write_text(f"print({json.dumps(json.dumps(printed))})\n")
    config = ExecutionConfig(policy_path=tmp_path / "clo" / "policy.yaml", trace_dir=tmp_path)
    return CLISubprocessAdapter().evaluate(RunnerOutput(stdout="ran\n"), tmp_path, MANIFEST, config)


class TestResultShape:
    """R1."""

    def test_constraints_and_evidence_reference_come_through_with_the_metrics(
        self, tmp_path: Path
    ) -> None:
        result = _evaluate(
            tmp_path,
            {
                "aggregate_metrics": {"score": 0.7},
                "constraints": {"quality": "passed", "audit": "unverified", "latency": "failed"},
                "evidence_ref": "runs/run-17",
                "evaluator_version": "2",
                "details": {"per_case": []},
            },
        )

        assert result.aggregate_metrics == {"score": 0.7}
        assert result.constraints == {
            "quality": "passed",
            "audit": "unverified",
            "latency": "failed",
        }
        assert result.evidence_ref == "runs/run-17"
        assert result.evaluator_version == "2"
        assert result.details == {"per_case": []}

    def test_a_result_that_names_neither_still_loads_with_empty_defaults(
        self, tmp_path: Path
    ) -> None:
        result = _evaluate(tmp_path, {"aggregate_metrics": {"score": 0.7}})

        assert result.aggregate_metrics == {"score": 0.7}
        assert result.constraints == {}
        assert result.evidence_ref is None


class TestFeasibility:
    """R2."""

    @pytest.mark.parametrize(
        ("constraints", "feasible"),
        [
            ({}, True),
            ({"a": "passed"}, True),
            ({"a": "passed", "b": "passed"}, True),
            ({"a": "failed"}, False),
            ({"a": "unverified"}, False),
            ({"a": "passed", "b": "unverified"}, False),
            ({"a": "failed", "b": "unverified"}, False),
        ],
    )
    def test_a_result_is_feasible_only_when_every_constraint_passed(
        self, constraints: dict[str, str], feasible: bool
    ) -> None:
        result = EvaluationResult.model_validate(
            {"aggregate_metrics": {"score": 0.5}, "constraints": constraints}
        )

        assert result.feasible is feasible


class TestNothingAddedHoldsProse:
    """R8: statuses are a closed set and names and references are single-line identifiers."""

    @pytest.mark.parametrize(
        "constraints",
        [
            {"quality": "mostly fine"},
            {"quality": "PASSED"},
            {"quality": True},
            {"two words": "passed"},
            {"line\nbreak": "passed"},
            {"a=b": "passed"},
            {"": "passed"},
        ],
    )
    def test_a_constraint_that_is_not_a_name_with_a_status_is_a_broken_evaluation(
        self, tmp_path: Path, constraints: dict[str, object]
    ) -> None:
        with pytest.raises(EvaluatorFailure):
            _evaluate(tmp_path, {"aggregate_metrics": {"score": 0.9}, "constraints": constraints})

    @pytest.mark.parametrize("evidence", ["two\nlines", "", 17])
    def test_an_evidence_reference_that_is_not_a_single_line_string_is_a_broken_evaluation(
        self, tmp_path: Path, evidence: object
    ) -> None:
        with pytest.raises(EvaluatorFailure):
            _evaluate(tmp_path, {"aggregate_metrics": {"score": 0.9}, "evidence_ref": evidence})
