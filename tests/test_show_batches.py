"""``clo show <ref> --view batches`` lists the batches at a revision from local records (R4, O5).

It makes no plugin call, writes nothing and takes no lock, so it works after a restart and while
another operation holds the project. The existing ``clo show`` of a recorded card is untouched.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from clo.core.active_operation import hold_project
from tests.plugin_support import (
    ObservingPlugin,
    Unanswered,
    clo,
    document,
    error,
    evidence_file,
    make_project,
    manifest,
    output_snapshot,
    project_history,
    ref,
    rubric_text,
    run,
    run_question,
    summary_declaration,
)

RUBRIC = rubric_text(
    [run_question("q-ticks", "sample")],
    [summary_declaration("s-median", "q-ticks", "sample", "median")],
)
ENTRY_KEYS = {
    "failures",
    "batch_id",
    "execution_id",
    "at",
    "time",
    "counts",
    "outputs",
    "observations",
    "summaries",
    "evidence_status",
}


class Counter(ObservingPlugin):
    pass


class Limited(ObservingPlugin):
    realizable = 1
    limitation = "single_realization"


def _commits(project: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(project), "rev-list", "--all"], capture_output=True, text=True, check=True
    ).stdout


def _show(project: Path, *args: str, request: object | None = None) -> Any:
    return clo(project, "show", *args, "--view", "batches", request=request)


def _two_batches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, dict[str, Any], dict[str, Any], Path]:
    project = make_project(tmp_path, ref(Counter), files={"clo/rubric.json": RUBRIC})
    monkeypatch.setattr(Counter, "answers", {"q-ticks": [1, 5]})
    first = document(run(project, {"count": 2}))
    attempt = Counter.seen["execute"].evidence_dir
    monkeypatch.setattr(Counter, "answers", {"q-ticks": [3, Unanswered("unreadable")]})
    second = document(run(project, {"count": 2}))
    return project, first, second, attempt


def test_the_listing_holds_each_batch_as_the_run_recorded_it_without_calling_the_plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, first, second, _ = _two_batches(tmp_path, monkeypatch)
    Counter.calls.clear()

    result = document(_show(project, "HEAD"))

    assert (result["operation"], result["disposition"]) == ("show", "succeeded")
    assert "combined" not in result
    first_entry, second_entry = result["batches"]
    assert [e["batch_id"] for e in result["batches"]] == [first["batch_id"], second["batch_id"]]
    assert first_entry["time"] < second_entry["time"]
    for entry, recorded in ((first_entry, first), (second_entry, second)):
        assert set(entry) == ENTRY_KEYS
        assert entry["execution_id"] == recorded["execution_id"]
        assert entry["at"] == recorded["at"]
        assert entry["counts"] == {"samples_requested": 2, "samples_actual": 2, "completed": 2}
        assert entry["outputs"] == recorded["outputs"]
        assert entry["observations"] == recorded["observations"]
        assert entry["summaries"] == recorded["summaries"]
        assert entry["evidence_status"] == "ok"
    assert Counter.calls == []


def test_a_reported_sampling_limitation_appears_in_the_batch_entry(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Limited))
    document(run(project, {"count": 3}))

    (entry,) = document(_show(project, "HEAD"))["batches"]

    assert entry["counts"] == {"samples_requested": 3, "samples_actual": 1, "completed": 1}
    assert entry["sampling_limitation"] == "single_realization"


def test_the_listing_works_while_another_operation_holds_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, first, second, _ = _two_batches(tmp_path, monkeypatch)

    with hold_project(
        project, kind="run", run_id="run-other", branch=None, events_file="clo/output/e.jsonl"
    ):
        result = document(_show(project, "HEAD"))

    assert [e["batch_id"] for e in result["batches"]] == [first["batch_id"], second["batch_id"]]


def test_a_revision_without_batches_lists_none(tmp_path: Path) -> None:
    files = {"clo/manifest.json": manifest(ref(Counter))}
    project, (first, second) = project_history(
        tmp_path, [{**files, "a.txt": "1"}, {**files, "a.txt": "2"}]
    )
    document(run(project, {"at": first}))

    assert document(_show(project, second))["batches"] == []
    assert [e["at"] for e in document(_show(project, first))["batches"]] == [first]


def test_the_listing_reports_the_current_evidence_status_of_each_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, first, _, first_attempt = _two_batches(tmp_path, monkeypatch)
    evidence_file(first_attempt, first["outputs"][1]).unlink()

    first_entry, second_entry = document(_show(project, "HEAD"))["batches"]

    assert (first_entry["evidence_status"], second_entry["evidence_status"]) == ("missing", "ok")


@pytest.mark.parametrize("via", ["flag", "request"])
def test_the_combined_view_is_computed_on_read_and_stored_nowhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, via: str
) -> None:
    project, first, second, _ = _two_batches(tmp_path, monkeypatch)
    named = [first["batch_id"], second["batch_id"]]
    before = output_snapshot(project)

    if via == "flag":
        done = _show(project, "HEAD", "--combine", named[0], "--combine", named[1])
    else:
        done = _show(project, "HEAD", request={"combine": named})
    result = document(done)

    assert output_snapshot(project) == before
    assert len(result["batches"]) == 2
    combined = result["combined"]
    assert combined["at"] == first["at"]
    assert combined["sources"] == named
    assert combined["excluded"] == []
    (summary,) = combined["summaries"]
    assert (summary["summary_id"], summary["value"]) == ("s-median", 3)
    assert (summary["total"], summary["available"], summary["missing"]) == (4, 3, 1)
    assert summary["by_source"] == [
        {"source": named[0], "total": 2, "available": 2, "missing": 0},
        {"source": named[1], "total": 2, "available": 1, "missing": 1},
    ]


def test_a_batch_left_out_of_the_combined_view_is_named_with_its_evidence_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, first, second, first_attempt = _two_batches(tmp_path, monkeypatch)
    evidence_file(first_attempt, first["outputs"][0]).write_bytes(b"tampered")

    result = document(
        _show(project, "HEAD", "--combine", first["batch_id"], "--combine", second["batch_id"])
    )

    combined = result["combined"]
    assert combined["sources"] == [second["batch_id"]]
    assert combined["excluded"] == [
        {"batch_id": first["batch_id"], "reason": "evidence", "outcome": "mismatched"}
    ]
    (summary,) = combined["summaries"]
    assert (summary["value"], summary["total"], summary["available"]) == (3, 2, 1)


def test_an_unknown_revision_is_refused_with_the_revision_error(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Counter))

    failure = error(_show(project, "no-such-revision"), 1)

    assert (failure["operation"], failure["code"], failure["stage"]) == (
        "show",
        "REVISION_NOT_FOUND",
        "project_state",
    )


def test_a_batch_id_that_names_no_batch_at_the_revision_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _, _, _ = _two_batches(tmp_path, monkeypatch)

    failure = error(_show(project, "HEAD", "--combine", "batch-nope"), 1)

    assert (failure["operation"], failure["code"]) == ("show", "INVALID_REQUEST")
    (field_error,) = failure["details"]["errors"]
    assert (field_error["path"], field_error["code"]) == ("combine[0]", "ID_UNKNOWN")


def test_a_view_the_command_does_not_yet_answer_is_refused(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Counter))

    failure = error(clo(project, "show", "HEAD", "--view", "diff"), 1)

    assert (failure["operation"], failure["code"]) == ("show", "INVALID_REQUEST")
    (field_error,) = failure["details"]["errors"]
    assert (field_error["path"], field_error["code"]) == ("view", "FIELD_VALUE")


def test_the_listing_does_not_move_the_checkout_or_create_a_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _, _, _ = _two_batches(tmp_path, monkeypatch)
    before = _commits(project)

    document(_show(project, "HEAD"))

    assert _commits(project) == before
