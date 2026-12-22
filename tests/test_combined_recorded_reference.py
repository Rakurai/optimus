"""Recorded try answers are the combined view's reference for context (issue 324, R6).

When the try recorded answers (``RecordedTry``, which ``change`` will supply), they are the first
source, ``recorded``, and the reference: every named batch is judged against their measurement
contexts, and a batch that differs for a question is left out with reason ``context``. The recorded
source is never left out. The newest-source rule applies only when no recorded answers exist. No
command supplies a recorded try yet, so this is tested at ``combine_batches``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from clo.core.combined import combine_batches
from clo.models.caller import BatchEntry
from clo.models.rubric import SummaryDeclaration
from tests.plugin_support import (
    ReusingPlugin,
    document,
    evidence_file,
    make_project,
    ref,
    rubric_text,
    run,
    summary_declaration,
    vlm_question,
)
from tests.recorded_support import entries, recorded_answer, stored_batches

DECLARATIONS = [
    SummaryDeclaration.model_validate(
        summary_declaration("s-median", "q-score", "output", "median")
    )
]
RUBRIC = rubric_text(
    [vlm_question("q-score", "integer")],
    [summary_declaration("s-median", "q-score", "output", "median")],
)


class Judge(ReusingPlugin):
    pass


def _recorded(*answers: Any) -> Any:
    from clo.models.batch import RecordedTry

    return RecordedTry(samples=[], observations=list(answers))


def _project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scores: list[tuple[str, int]]
) -> tuple[Path, list[BatchEntry]]:
    """One batch per ``(context, score)``, oldest first, each answered by its own computation."""
    project = make_project(tmp_path, ref(Judge), files={"clo/rubric.json": RUBRIC})
    monkeypatch.setattr(Judge, "distinct", True)
    for context, score in scores:
        monkeypatch.setattr(Judge, "context", context)
        monkeypatch.setattr(Judge, "computed_answers", {"q-score": score})
        document(run(project))
    return project, entries(project)


def _view(batches: list[BatchEntry], recorded: Any) -> dict[str, Any]:
    at = batches[0].at
    combined = (
        combine_batches(at, DECLARATIONS, batches)
        if recorded is None
        else combine_batches(at, DECLARATIONS, batches, recorded)
    )
    view: dict[str, Any] = combined.model_dump(mode="json", exclude_none=True)
    return view


def test_batches_are_judged_against_the_recorded_answers_not_the_newest_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, batches = _project(tmp_path, monkeypatch, [("ctx-a", 1), ("ctx-b", 9)])
    older, newest = batches

    view = _view(batches, _recorded(recorded_answer("q-score", 5, context="ctx-a")))

    assert view["sources"] == ["recorded", older.batch_id]
    assert view["excluded"] == [{"batch_id": newest.batch_id, "reason": "context"}]
    (summary,) = view["summaries"]
    assert (summary["value"], summary["total"]) == (3.0, 2)
    assert [s["source"] for s in summary["by_source"]] == ["recorded", older.batch_id]


def test_the_recorded_source_is_never_left_out_even_when_every_batch_disagrees(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, batches = _project(tmp_path, monkeypatch, [("ctx-b", 1), ("ctx-b", 9)])

    view = _view(batches, _recorded(recorded_answer("q-score", 5, context="ctx-a")))

    assert view["sources"] == ["recorded"]
    assert view["excluded"] == [{"batch_id": b.batch_id, "reason": "context"} for b in batches]
    (summary,) = view["summaries"]
    assert (summary["value"], summary["total"]) == (5, 1)


def test_a_batch_left_out_for_its_evidence_is_not_also_judged_for_its_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, batches = _project(tmp_path, monkeypatch, [("ctx-b", 1), ("ctx-a", 9)])
    stored = stored_batches(project)[0]
    attempt = project / "clo" / "output" / stored.run_id / "evidence" / stored.attempt_id
    evidence_file(attempt, stored.outputs[0].model_dump(mode="json")).unlink()
    batches = entries(project)

    view = _view(batches, _recorded(recorded_answer("q-score", 5, context="ctx-a")))

    assert view["sources"] == ["recorded", batches[1].batch_id]
    assert view["excluded"] == [
        {"batch_id": batches[0].batch_id, "reason": "evidence", "outcome": "missing"}
    ]


def test_a_recorded_try_with_no_answers_leaves_the_newest_source_as_the_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, batches = _project(tmp_path, monkeypatch, [("ctx-a", 1), ("ctx-b", 9)])
    older, newest = batches

    view = _view(batches, _recorded())

    assert view["sources"] == [newest.batch_id]
    assert view["excluded"] == [{"batch_id": older.batch_id, "reason": "context"}]


def test_without_a_recorded_try_the_newest_source_is_the_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, batches = _project(tmp_path, monkeypatch, [("ctx-a", 1), ("ctx-b", 9)])
    older, newest = batches

    view = _view(batches, None)

    assert view["sources"] == [newest.batch_id]
    assert view["excluded"] == [{"batch_id": older.batch_id, "reason": "context"}]
