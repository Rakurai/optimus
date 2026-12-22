"""``clo run`` sends ``vlm`` questions to the optional ``analyze`` hook once per output (R4, P1).

Each case drives the real command against ``AnalyzingPlugin`` or ``ObservingPlugin`` of
``tests/plugin_support.py``. ``analyze`` runs after ``observe``, reads the output's file at the path
it is given, and its answers belong to the output it analyzed whatever subject it names, because
the request carries no execution identity. A failure costs only the affected output's answers.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

from tests.plugin_support import (
    Answer,
    AnalyzingPlugin,
    ObservingPlugin,
    clo,
    document,
    make_project,
    ref,
    rubric_text,
    run_question,
    vlm_question,
)

RUBRIC = rubric_text(
    [
        run_question("q-ticks", "sample", "integer"),
        vlm_question("q-seen", "boolean"),
        vlm_question("q-caption", "text"),
    ]
)
ANSWERS: dict[str, dict[str, Answer]] = {
    "q-seen": {"output-1-1": False, "output-2-1": True},
    "q-caption": {"output-1-1": "", "output-2-1": "a lighthouse"},
}


class Analyzing(AnalyzingPlugin):
    answers: ClassVar[dict[str, Any]] = {"q-ticks": [1, 2]}
    vlm_answers: ClassVar[dict[str, dict[str, Answer]]] = ANSWERS


class FailsOnTheSecond(Analyzing):
    failing_outputs = frozenset({"output-2-1"})


class SkipsACaption(Analyzing):
    vlm_answers: ClassVar[dict[str, dict[str, Answer]]] = {
        "q-seen": ANSWERS["q-seen"],
        "q-caption": {"output-2-1": "a lighthouse"},
    }


class NoAnalyze(ObservingPlugin):
    answers: ClassVar[dict[str, Any]] = {"q-ticks": [1, 2]}


def _vlm(result: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    return {
        (o["question_id"], o["subject"]["output_id"]): o
        for o in result["observations"]
        if o["source"] == "vlm"
    }


def test_analyze_runs_once_per_output_after_observe_with_the_vlm_questions_and_the_output_file(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(Analyzing), files={"clo/rubric.json": RUBRIC})

    result = document(clo(project, "run", "--count", "2"))

    assert Analyzing.calls == ["describe", "execute", "observe", "analyze", "analyze"]
    assert [q.question_id for q in Analyzing.seen["observe"].questions] == ["q-ticks"]
    requests = Analyzing.seen["analyze"]
    assert [r.output.output_id for r in requests] == ["output-1-1", "output-2-1"]
    for request in requests:
        assert [q.question_id for q in request.questions] == ["q-seen", "q-caption"]
        assert request.earlier_answers == []
        assert request.deadline_seconds > 0
        assert request.path.is_absolute()
    assert Analyzing.seen["analyzed"] == {
        "output-1-1": b"sample 1 output 1",
        "output-2-1": b"sample 2 output 1",
    }
    vlm = _vlm(result)
    assert len(vlm) == 4
    seen = vlm[("q-seen", "output-1-1")]
    assert (seen["availability"], seen["value"]) == ("available", False)
    assert vlm[("q-caption", "output-1-1")]["value"] == ""
    assert vlm[("q-caption", "output-2-1")]["value"] == "a lighthouse"
    assert seen["subject"] == {
        "execution_id": result["execution_id"],
        "sample_id": "sample-1",
        "output_id": "output-1-1",
    }
    assert seen["output"] == result["outputs"][0]
    assert sum(1 for o in result["observations"] if o["source"] == "run") == 2


def test_an_analyze_failure_leaves_only_that_outputs_answers_unavailable_and_keeps_both_outputs(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(FailsOnTheSecond), files={"clo/rubric.json": RUBRIC})

    done = clo(project, "run", "--count", "2")

    result = document(done)
    assert FailsOnTheSecond.calls.count("analyze") == 2
    assert [o["output_id"] for o in result["outputs"]] == ["output-1-1", "output-2-1"]
    vlm = _vlm(result)
    assert len(vlm) == 4
    for question in ("q-seen", "q-caption"):
        assert vlm[(question, "output-1-1")]["availability"] == "available"
        failed = vlm[(question, "output-2-1")]
        assert failed["availability"] == "unavailable"
        assert failed["reason"]
        assert "value" not in failed
    assert all(o["availability"] == "available" for o in result["observations"] if o["source"] == "run")
    (warning,) = result["warnings"]
    assert warning.startswith("infrastructure: ")
    assert "RuntimeError" in warning
    assert "do not leak" not in done.stdout + done.stderr


def test_a_question_that_analyze_leaves_unanswered_is_unavailable_with_a_reason(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(SkipsACaption), files={"clo/rubric.json": RUBRIC})

    result = document(clo(project, "run", "--count", "2"))

    vlm = _vlm(result)
    assert vlm[("q-seen", "output-1-1")]["availability"] == "available"
    skipped = vlm[("q-caption", "output-1-1")]
    assert (skipped["availability"], bool(skipped["reason"])) == ("unavailable", True)
    assert vlm[("q-caption", "output-2-1")]["value"] == "a lighthouse"


def test_a_plugin_without_analyze_leaves_the_vlm_answers_unavailable_with_a_reason(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(NoAnalyze), files={"clo/rubric.json": RUBRIC})

    result = document(clo(project, "run", "--count", "2"))

    assert NoAnalyze.calls == ["describe", "execute", "observe"]
    assert len(result["outputs"]) == 2
    vlm = _vlm(result)
    assert len(vlm) == 4
    assert all(o["availability"] == "unavailable" and o["reason"] for o in vlm.values())
    assert all(o["availability"] == "available" for o in result["observations"] if o["source"] == "run")


def test_analyze_is_not_called_when_the_rubric_has_no_vlm_question(tmp_path: Path) -> None:
    rubric = rubric_text([run_question("q-ticks", "sample", "integer")])
    project = make_project(tmp_path, ref(Analyzing), files={"clo/rubric.json": rubric})

    document(clo(project, "run", "--count", "2"))

    assert Analyzing.calls == ["describe", "execute", "observe"]

