"""Verdicts rest on complete comparable evidence and on one supported judgment per condition."""

from typing import Any

from clo.evidence import assess, baseline_error

SPEED = {
    "type": "mechanical",
    "summary_id": "speed",
    "relative": "difference",
    "comparator": "ge",
    "threshold": 96,
}
JUDGED = {"type": "interpretive", "text": "Is the result usable?"}


def summary(value: Any, available: int = 2, total: int = 2, sid: str = "speed") -> dict[str, Any]:
    return {
        "summary_id": sid,
        "value": value,
        "answer_ids": [f"a{n}" for n in range(available)],
        "total": total,
        "available": available,
        "missing": total - available,
    }


def judgment(result: str = "met", **fields: Any) -> dict[str, Any]:
    return {"condition": 1, "result": result, "rationale": "Looks right.", **fields}


def verdict(judgments: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    mandate = {"conditions": [SPEED, JUDGED]}
    interpretation = {"judgments": judgments, "scope_files": ["out/a.png"], **extra}
    return assess(mandate, [summary(352)], [summary(256)], interpretation)


def test_partial_baseline_stops_a_relative_comparison_but_not_unrelated_questions():
    mandate = {"conditions": [SPEED]}
    assert "incomplete" in (baseline_error(mandate, [summary(256, available=1)]) or "")
    assert baseline_error(mandate, [summary(256), summary(None, 0, 2, sid="other")]) is None


def test_incomplete_candidate_cannot_attain_or_fail_a_target_alone():
    mandate = {"conditions": [SPEED]}
    baseline = [summary(256)]
    assert assess(mandate, [summary(352)], baseline, {})["verdict"] == "met"
    for value in (352, 300):
        partial = assess(mandate, [summary(value, available=1)], baseline, {})
        assert partial["verdict"] == "inconclusive"
    other = {"type": "mechanical", "summary_id": "size", "comparator": "le", "threshold": 1}
    both = {"conditions": [SPEED, other]}
    failed = assess(both, [summary(352, available=1), summary(5, sid="size")], baseline, {})
    assert failed["verdict"] == "unmet"


def test_contradictory_judgments_for_one_condition_cannot_decide_success():
    cited = {"files": ["out/a.png"]}
    assert verdict([judgment(**cited)])["verdict"] == "met"
    for pair in ([judgment("unmet"), judgment(**cited)], [judgment(**cited), judgment(**cited)]):
        assert verdict(pair)["conditions"][1]["result"] == "inconclusive"


def test_success_needs_a_reason_and_citations_that_resolve_to_evidence_in_scope():
    for bad in (
        judgment(),
        judgment(files=["elsewhere.png"]),
        judgment(files=["out/a.png", "elsewhere.png"]),
        judgment(answer_ids=["unrelated"]),
        judgment(files=["out/a.png"], rationale=" "),
    ):
        assert verdict([bad])["verdict"] == "inconclusive"
    assert verdict([judgment(answer_ids=["a0"])])["verdict"] == "met"


def test_negative_findings_stand_without_resolved_citations():
    unmet = verdict([judgment("unmet", files=["elsewhere.png"])])
    assert unmet["verdict"] == "unmet"
    assert unmet["conditions"][1]["evidence"]["files"] == []


def test_judgment_of_a_missing_or_mechanical_condition_is_not_support():
    stray = judgment(condition=7, files=["out/a.png"])
    wrong = judgment(condition=0, files=["out/a.png"])
    result = verdict([stray, wrong])
    assert result["verdict"] == "inconclusive"
    assert "[0, 7]" in result["reason"]


def test_judgment_for_unknown_index_prevents_interpretive_attainment():
    cited = judgment(files=["out/a.png"])
    assert verdict([cited, judgment(condition=3)])["verdict"] == "inconclusive"


def test_qualitative_answers_can_support_success_but_unavailable_answers_cannot():
    interpretation = {"judgments": [judgment(condition=0, answer_ids=["a"])]}
    item = {"summary": None, "answer_ids": ["a"], "contributing_ids": []}
    mandate = {"conditions": [JUDGED]}
    assert assess(mandate, [item], [], interpretation)["verdict"] == "inconclusive"
    item["contributing_ids"] = ["a"]
    assert assess(mandate, [item], [], interpretation)["verdict"] == "met"
