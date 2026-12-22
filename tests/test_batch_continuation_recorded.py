"""The sample sequence and the earlier answers cover the try's own records (issue 324, R5).

``next_sample_index`` and ``earlier_answers_of`` in ``core/batches.py`` are the one place that
decides what a run continues from. Given the samples and answers the try recorded at the revision
(``RecordedTry``, which ``change`` will supply), they count them with the batches: the index follows
the highest of all, and the try's answers come first, ahead of every batch's. With no recorded try
they behave as before. No command supplies a recorded try yet, so this is tested at the functions.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from clo.core.batches import earlier_answers_of, next_sample_index
from clo.models.plugin import Observation, SampleRecord
from tests.plugin_support import (
    ReusingPlugin,
    SamplingPlugin,
    Unanswered,
    document,
    make_project,
    ref,
    rubric_text,
    run,
    vlm_question,
)
from tests.recorded_support import recorded_answer, recorded_samples, stored_batches


def _recorded(samples: list[SampleRecord], observations: list[Observation] | None = None) -> Any:
    from clo.models.batch import RecordedTry

    return RecordedTry(samples=samples, observations=observations or [])


class Counting(SamplingPlugin):
    pass


class Judge(ReusingPlugin):
    pass


def _two_batches_of_two(tmp_path: Path) -> Path:
    project = make_project(tmp_path, ref(Counting))
    document(run(project, {"count": 2}))
    document(run(project, {"count": 2}))
    return project


def test_without_a_recorded_try_the_index_follows_the_batches_and_starts_at_one(
    tmp_path: Path,
) -> None:
    project = _two_batches_of_two(tmp_path)

    assert next_sample_index(stored_batches(project)) == 5
    assert next_sample_index([]) == 1


def test_a_recorded_try_with_no_batches_continues_after_its_samples(tmp_path: Path) -> None:
    recorded = _recorded(recorded_samples(1, 4))

    assert next_sample_index([], recorded) == 5


def test_the_highest_index_of_the_try_and_the_batches_decides(tmp_path: Path) -> None:
    project = _two_batches_of_two(tmp_path)
    batches = stored_batches(project)

    assert next_sample_index(batches, _recorded(recorded_samples(1, 9))) == 10
    assert next_sample_index(batches, _recorded(recorded_samples(1, 2))) == 5


def test_a_try_recorded_with_no_samples_changes_nothing(tmp_path: Path) -> None:
    project = _two_batches_of_two(tmp_path)

    assert next_sample_index(stored_batches(project), _recorded([])) == 5
    assert next_sample_index([], _recorded([])) == 1


RUBRIC = rubric_text([vlm_question("q-score", "integer")])


def _answered_batch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    project = make_project(tmp_path, ref(Judge), files={"clo/rubric.json": RUBRIC})
    monkeypatch.setattr(Judge, "distinct", True)
    monkeypatch.setattr(Judge, "computed_answers", {"q-score": 7})
    document(run(project))
    return project


def test_the_trys_answers_come_first_and_each_batch_answer_follows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _answered_batch(tmp_path, monkeypatch)
    batches = stored_batches(project)
    recorded = _recorded([], [recorded_answer("q-score", 3)])

    answers = earlier_answers_of(batches, recorded)

    assert [(a.answer, a.source_identity) for a in answers] == [
        (3, "try-exec/try-sample-1/try-output-1"),
        (7, f"{batches[0].execution_id}/sample-1/output-1-1"),
    ]
    assert answers[0].content_digest == "sha256:" + "ab" * 32
    assert answers[0].measurement_context == "ctx-a"
    assert answers[0].question_id == "q-score"


def test_a_recorded_answer_that_cannot_be_reused_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _answered_batch(tmp_path, monkeypatch)
    batches = stored_batches(project)
    recorded = _recorded(
        [],
        [
            recorded_answer("q-score", Unanswered("not measured")),
            recorded_answer("q-score", 4, context=None),
            recorded_answer("q-score", 5, digest=None),
        ],
    )

    answers = earlier_answers_of(batches, recorded)

    assert [a.answer for a in answers] == [7]


def test_without_a_recorded_try_the_answers_are_the_batches_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _answered_batch(tmp_path, monkeypatch)

    assert [a.answer for a in earlier_answers_of(stored_batches(project))] == [7]
    assert earlier_answers_of([]) == []
