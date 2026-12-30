"""A measured target can only be attained with sufficient evidence."""

from clo.evidence import assess, baseline_error


def test_zero_baseline_works_only_for_difference():
    question = {"summary_id": "speed", "value": 0, "missing": 0}
    metric = {
        "type": "mechanical",
        "summary_id": "speed",
        "relative": "fractional_increase",
        "comparator": "ge",
        "threshold": 3,
    }
    mandate = {"conditions": [metric]}
    assert baseline_error(mandate, [question])
    metric["relative"] = "difference"
    assert baseline_error(mandate, [question]) is None
    result = assess(mandate, [dict(question, value=3)], [question], {})
    assert result["verdict"] == "met"


def test_failed_condition_takes_precedence_over_missing_evidence():
    target = {"type": "mechanical", "summary_id": "speed", "comparator": "ge", "threshold": 3}
    mandate = {"conditions": [target, {"type": "interpretive", "text": "Is the result usable?"}]}
    measurement = {"summary_id": "speed", "value": 2, "missing": 0}
    assert assess(mandate, [measurement], [], {})["verdict"] == "unmet"
    assert assess(mandate, [dict(measurement, value=3)], [], {})["verdict"] == "inconclusive"
