"""``clo run`` reads the rubric at the executed revision and refuses a rubric it cannot use (R1).

Each case drives the real command against ``ObservingPlugin`` of ``tests/plugin_support.py``. The
rubric file is part of the revision, so a ``--at`` run reads the file as that revision holds it.
A refused rubric stops the run after ``describe`` and before any execution, with the field error
paths that the caller contract's validation spells.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.models.plugin import Question
from tests.plugin_support import (
    ObservingPlugin,
    clo,
    document,
    error,
    make_project,
    manifest,
    project_history,
    ref,
    rubric_text,
    run,
    run_question,
    summary_declaration,
    vlm_question,
)

RUBRIC_FIXTURE = Path(__file__).parent.parent / "docs" / "fixtures" / "caller" / "rubric.json"


class Plugin(ObservingPlugin):
    pass


def _fixture_questions() -> list[Question]:
    return [Question.model_validate(q) for q in json.loads(RUBRIC_FIXTURE.read_text())["questions"]]


def test_the_rubric_at_head_reaches_execute_whole_and_observe_as_its_run_questions(
    tmp_path: Path,
) -> None:
    project = make_project(
        tmp_path, ref(Plugin), files={"clo/rubric.json": RUBRIC_FIXTURE.read_text()}
    )
    questions = _fixture_questions()

    result = document(run(project))

    executed, observed = Plugin.seen["execute"], Plugin.seen["observe"]
    assert executed.rubric == questions
    assert observed.request.rubric == questions
    assert [q.question_id for q in observed.questions] == ["q-duration", "q-warning-count"]
    assert Plugin.calls == ["describe", "execute", "observe"]
    assert [w for w in result["warnings"] if "rubric" in w.lower()] == []


def test_an_absent_rubric_is_zero_questions_and_zero_summaries(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))

    result = document(run(project))

    assert Plugin.seen["execute"].rubric == []
    assert Plugin.seen["observe"].questions == []
    assert (result["observations"], result["summaries"]) == ([], [])


def test_an_at_run_reads_the_rubric_as_the_named_revision_holds_it(tmp_path: Path) -> None:
    older = rubric_text([run_question("q-older")])
    newer = rubric_text([run_question("q-newer")])
    project, (first, _second) = project_history(
        tmp_path,
        [
            {"clo/manifest.json": manifest(ref(Plugin)), "clo/rubric.json": older},
            {"clo/rubric.json": newer},
        ],
    )

    document(clo(project, "run", "--at", first))

    assert [q.question_id for q in Plugin.seen["execute"].rubric] == ["q-older"]
    assert [q.question_id for q in Plugin.seen["observe"].questions] == ["q-older"]


def test_an_at_run_of_a_revision_without_a_rubric_has_none_even_when_the_tip_has_one(
    tmp_path: Path,
) -> None:
    project, (first, _second) = project_history(
        tmp_path,
        [
            {"clo/manifest.json": manifest(ref(Plugin))},
            {"clo/rubric.json": rubric_text([run_question("q-newer")])},
        ],
    )

    document(clo(project, "run", "--at", first))

    assert Plugin.seen["execute"].rubric == []


def test_vlm_questions_reach_execute_and_not_observe(tmp_path: Path) -> None:
    rubric = rubric_text([run_question("q-run"), vlm_question("q-image")])
    project = make_project(tmp_path, ref(Plugin), files={"clo/rubric.json": rubric})

    document(run(project))

    assert [q.question_id for q in Plugin.seen["execute"].rubric] == ["q-run", "q-image"]
    assert [q.question_id for q in Plugin.seen["observe"].questions] == ["q-run"]


def _rubric_with(
    *, questions: list[dict[str, object]], summaries: list[dict[str, object]] | None = None
) -> str:
    return rubric_text(questions, summaries or [])


REFUSED = [
    pytest.param("{not json", "rubric", "FIELD_VALUE", id="not-json"),
    pytest.param(
        _rubric_with(questions=[{**run_question("q-1"), "bogus": 1}]),
        "rubric.questions[0].bogus",
        "FIELD_UNKNOWN",
        id="unknown-question-key",
    ),
    pytest.param(
        _rubric_with(questions=[{k: v for k, v in run_question("q-1").items() if k != "text"}]),
        "rubric.questions[0].text",
        "FIELD_REQUIRED",
        id="missing-question-text",
    ),
    pytest.param(
        _rubric_with(questions=[run_question("q-1", answer_type="decimal")]),
        "rubric.questions[0].answer_type",
        "FIELD_VALUE",
        id="unknown-answer-type",
    ),
    pytest.param(
        _rubric_with(questions=[run_question("q-1"), run_question("q-1")]),
        "rubric.questions[1].question_id",
        "FIELD_VALUE",
        id="duplicate-question-id",
    ),
    pytest.param(
        _rubric_with(questions=[{**run_question("q-1"), "measurement": "not_declared"}]),
        "rubric.questions[0].measurement",
        "ID_UNKNOWN",
        id="undeclared-measurement",
    ),
    pytest.param(
        _rubric_with(
            questions=[{k: v for k, v in run_question("q-1").items() if k != "measurement"}]
        ),
        "rubric.questions[0].measurement",
        "FIELD_REQUIRED",
        id="run-question-without-measurement",
    ),
    pytest.param(
        _rubric_with(questions=[{**vlm_question("q-1"), "subject_scope": "sample"}]),
        "rubric.questions[0].subject_scope",
        "FIELD_VALUE",
        id="vlm-question-not-at-output-scope",
    ),
    pytest.param(
        _rubric_with(
            questions=[run_question("q-1", "sample")],
            summaries=[
                {**summary_declaration("s-1", "q-1", "sample", "count"), "grouping": "by_sample"}
            ],
        ),
        "rubric.summaries[0].grouping",
        "FIELD_VALUE",
        id="unsupported-grouping",
    ),
    pytest.param(
        _rubric_with(
            questions=[run_question("q-1", "sample")],
            summaries=[summary_declaration("s-1", "q-other", "sample", "count")],
        ),
        "rubric.summaries[0].question_id",
        "ID_UNKNOWN",
        id="summary-of-unknown-question",
    ),
    pytest.param(
        _rubric_with(
            questions=[run_question("q-1", "sample", "boolean")],
            summaries=[summary_declaration("s-1", "q-1", "sample", "median")],
        ),
        "rubric.summaries[0].operation",
        "FIELD_VALUE",
        id="median-of-a-boolean-question",
    ),
    pytest.param(
        _rubric_with(
            questions=[run_question("q-1", "sample")],
            summaries=[summary_declaration("s-1", "q-1", "sample", "fraction")],
        ),
        "rubric.summaries[0].predicate",
        "FIELD_REQUIRED",
        id="fraction-without-predicate",
    ),
]


@pytest.mark.parametrize(("text", "path", "code"), REFUSED)
def test_a_rubric_that_is_malformed_or_unsupported_refuses_before_any_execution(
    tmp_path: Path, text: str, path: str, code: str
) -> None:
    project = make_project(tmp_path, ref(Plugin), files={"clo/rubric.json": text})

    failure = error(run(project), 1)

    assert (failure["code"], failure["category"], failure["stage"]) == (
        "INVALID_REQUEST",
        "refusal",
        "input",
    )
    (field_error,) = failure["details"]["errors"]
    assert (field_error["path"], field_error["code"]) == (path, code)
    assert field_error["correction"]
    assert Plugin.calls == ["describe"]
    assert not (project / "clo" / "output").exists()


def test_a_rubric_the_named_revision_holds_is_validated_not_the_tip_one(tmp_path: Path) -> None:
    project, (first, _second) = project_history(
        tmp_path,
        [
            {"clo/manifest.json": manifest(ref(Plugin)), "clo/rubric.json": "{not json"},
            {"clo/rubric.json": rubric_text([run_question("q-fine")])},
        ],
    )

    failure = error(clo(project, "run", "--at", first), 1)

    assert failure["code"] == "INVALID_REQUEST"
    assert failure["details"]["errors"][0]["path"] == "rubric"
