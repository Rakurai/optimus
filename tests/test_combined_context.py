"""The combined view pools answers only where the measurement context is equivalent (R5, C4, N3).

A batch's context for a question is the set of measurement contexts on the outputs it answered that
question for, and two contexts are equivalent when the strings are equal, no context equalling no
context. The reference is the newest source in the view: the run's own batch for ``clo run
--combine``, the last named batch for ``clo show --view batches --combine``. A named batch whose
context differs is left out under ``excluded`` with reason ``context``. A batch already left out for
its evidence is reported once, for the evidence.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.plugin_support import (
    ReusingPlugin,
    clo,
    document,
    evidence_file,
    make_project,
    ref,
    rubric_text,
    run,
    summary_declaration,
    vlm_question,
)

RUBRIC = rubric_text(
    [vlm_question("q-score", "integer")],
    [summary_declaration("s-median", "q-score", "output", "median")],
)


class Judge(ReusingPlugin):
    pass


def _project(tmp_path: Path) -> Path:
    return make_project(tmp_path, ref(Judge), files={"clo/rubric.json": RUBRIC})


def _record(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    context: str | None,
    score: int,
    **request: Any,
) -> dict[str, Any]:
    """A run whose one output is answered ``score`` under ``context``.

    Every output holds its own bytes, so a score is computed, never reused from an earlier batch.
    """
    monkeypatch.setattr(Judge, "distinct", True)
    monkeypatch.setattr(Judge, "context", context)
    monkeypatch.setattr(Judge, "computed_answers", {"q-score": score})
    return document(run(project, request))


def _median(combined: dict[str, Any]) -> tuple[Any, int, list[str]]:
    (summary,) = combined["summaries"]
    return summary["value"], summary["total"], [s["source"] for s in summary["by_source"]]


def test_a_named_batch_measured_under_another_context_is_left_out_of_the_run_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    earlier = _record(project, monkeypatch, "ctx-a", 1)

    own = _record(project, monkeypatch, "ctx-b", 9, combine=[earlier["batch_id"]])

    combined = own["combined"]
    assert combined["sources"] == [own["batch_id"]]
    assert combined["excluded"] == [{"batch_id": earlier["batch_id"], "reason": "context"}]
    assert _median(combined) == (9, 1, [own["batch_id"]])


def test_the_reference_is_the_runs_own_context_and_equal_contexts_still_pool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    other = _record(project, monkeypatch, "ctx-a", 1)
    same = _record(project, monkeypatch, "ctx-b", 5)

    own = _record(project, monkeypatch, "ctx-b", 9, combine=[other["batch_id"], same["batch_id"]])

    combined = own["combined"]
    assert combined["sources"] == [same["batch_id"], own["batch_id"]]
    assert combined["excluded"] == [{"batch_id": other["batch_id"], "reason": "context"}]
    assert _median(combined) == (7.0, 2, [same["batch_id"], own["batch_id"]])


def test_every_named_batch_is_left_out_when_the_run_measured_under_a_new_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    first = _record(project, monkeypatch, "ctx-b", 1)
    second = _record(project, monkeypatch, "ctx-b", 5)

    own = _record(project, monkeypatch, "ctx-a", 9, combine=[first["batch_id"], second["batch_id"]])

    combined = own["combined"]
    assert combined["sources"] == [own["batch_id"]]
    assert [(e["batch_id"], e["reason"]) for e in combined["excluded"]] == [
        (first["batch_id"], "context"),
        (second["batch_id"], "context"),
    ]


def test_a_batch_with_no_context_does_not_pool_with_one_that_has_a_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    contextless = _record(project, monkeypatch, None, 1)

    own = _record(project, monkeypatch, "ctx-a", 9, combine=[contextless["batch_id"]])

    assert own["combined"]["excluded"] == [
        {"batch_id": contextless["batch_id"], "reason": "context"}
    ]


def test_batches_with_no_context_pool_with_each_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    first = _record(project, monkeypatch, None, 1)

    own = _record(project, monkeypatch, None, 9, combine=[first["batch_id"]])

    assert own["combined"]["excluded"] == []
    assert _median(own["combined"]) == (5.0, 2, [first["batch_id"], own["batch_id"]])


def test_a_batch_left_out_for_its_evidence_is_not_also_listed_for_its_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    earlier = _record(project, monkeypatch, "ctx-a", 1)
    evidence_file(Judge.seen["execute"].evidence_dir, earlier["outputs"][0]).write_bytes(b"x")

    own = _record(project, monkeypatch, "ctx-b", 9, combine=[earlier["batch_id"]])

    assert own["combined"]["excluded"] == [
        {"batch_id": earlier["batch_id"], "reason": "evidence", "outcome": "mismatched"}
    ]


@pytest.mark.parametrize("newest", ["second", "first"])
def test_show_takes_the_last_named_batch_as_the_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, newest: str
) -> None:
    project = _project(tmp_path)
    first = _record(project, monkeypatch, "ctx-a", 1)
    second = _record(project, monkeypatch, "ctx-b", 9)
    named = {"second": [first, second], "first": [second, first]}[newest]
    flags = [flag for batch in named for flag in ("--combine", batch["batch_id"])]

    result = document(clo(project, "show", "HEAD", "--view", "batches", *flags))

    reference, left_out = named[-1], named[0]
    assert len(result["batches"]) == 2
    combined = result["combined"]
    assert combined["sources"] == [reference["batch_id"]]
    assert combined["excluded"] == [{"batch_id": left_out["batch_id"], "reason": "context"}]
    assert _median(combined)[1] == 1
