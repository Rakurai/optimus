"""One reading of a reported metric, whichever way a platform reports it (#115; R4).

A config of an evaluator subprocess's JSON and a typed adapter's Python call share
:class:`~clo.models.evaluation.EvaluationResult`.
"""

from __future__ import annotations

import pytest

from clo.models.evaluation import EvaluationResult


class TestAMetricIsOnlyUsableAsAFiniteNumber:
    @pytest.mark.parametrize(
        ("value", "problem"),
        [
            (True, "malformed"),
            ("0.5", "malformed"),
            (None, "malformed"),
            (float("nan"), "nonfinite"),
            (10**400, "nonfinite"),
        ],
    )
    def test_an_unusable_value_is_named_and_kept_out_of_the_metrics(
        self, value: object, problem: str
    ) -> None:
        from_python = EvaluationResult.model_validate({"aggregate_metrics": {"score": value}})

        assert from_python.aggregate_metrics == {}
        assert from_python.unusable_metrics == {"score": problem}

    @pytest.mark.parametrize(
        "extra", [{"aggregate_metrics": {"score": 1.0}}, {"evidence_ref": None}]
    )
    def test_unjudged_is_media_alone(self, extra: dict[str, object]) -> None:
        payload = {"judgment": "unjudged", "aggregate_metrics": {}, "evidence_ref": "m.png"}
        EvaluationResult.model_validate(payload)

        with pytest.raises(ValueError, match="unjudged"):
            EvaluationResult.model_validate({**payload, **extra})
