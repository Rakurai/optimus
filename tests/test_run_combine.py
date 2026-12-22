"""``clo run --combine`` returns the combined view of named batches (R3, C4).

The view holds, for each declared summary, the value over the answers of the named batches and of
the run's own batch, with a count per source. A batch whose evidence cannot be trusted is left out
and named in ``excluded``, never counted as zero. The view is computed on request and stored
nowhere.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from tests.plugin_support import (
    Answer,
    ObservingPlugin,
    Unanswered,
    batch_files,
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
    [
        summary_declaration("s-median", "q-ticks", "sample", "median"),
        summary_declaration("s-count", "q-ticks", "sample", "count"),
    ],
)


class Counter(ObservingPlugin):
    pass


def _project(tmp_path: Path) -> Path:
    return make_project(tmp_path, ref(Counter), files={"clo/rubric.json": RUBRIC})


def _run(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    answers: Sequence[Answer],
    **request: Any,
) -> dict[str, Any]:
    monkeypatch.setattr(Counter, "answers", {"q-ticks": answers})
    return document(run(project, {"count": len(answers), **request}))


def _coverage(source: str, total: int, available: int) -> dict[str, Any]:
    return {"source": source, "total": total, "available": available, "missing": total - available}


def _two_batches(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[str, Any], dict[str, Any], Path, Path]:
    first = _run(project, monkeypatch, [1, 5])
    first_attempt = Counter.seen["execute"].evidence_dir
    second = _run(project, monkeypatch, [3, Unanswered("The counter was unreadable.")])
    return first, second, first_attempt, Counter.seen["execute"].evidence_dir


@pytest.mark.parametrize("via", ["flag", "request"])
def test_the_combined_view_pools_the_named_batches_and_the_runs_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, via: str
) -> None:
    project = _project(tmp_path)
    first, second, _, _ = _two_batches(project, monkeypatch)
    monkeypatch.setattr(Counter, "answers", {"q-ticks": [7]})
    named = [first["batch_id"], second["batch_id"]]

    if via == "flag":
        done = clo(project, "run", "--combine", named[0], "--combine", named[1])
    else:
        done = run(project, {"combine": named})
    result = document(done)

    own = result["batch_id"]
    combined = result["combined"]
    assert combined["at"] == result["at"]
    assert combined["sources"] == [*named, own]
    assert combined["excluded"] == []
    assert combined["summaries"] == [
        {
            "summary_id": "s-median",
            "value": 4.0,
            "total": 5,
            "available": 4,
            "missing": 1,
            "by_source": [
                _coverage(named[0], 2, 2),
                _coverage(named[1], 2, 1),
                _coverage(own, 1, 1),
            ],
        },
        {
            "summary_id": "s-count",
            "value": 4,
            "total": 5,
            "available": 4,
            "missing": 1,
            "by_source": [
                _coverage(named[0], 2, 2),
                _coverage(named[1], 2, 1),
                _coverage(own, 1, 1),
            ],
        },
    ]
    assert [(s["summary_id"], s["value"], s["total"]) for s in result["summaries"]] == [
        ("s-median", 7, 1),
        ("s-count", 1, 1),
    ]


def test_a_run_without_combine_has_no_combined_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)

    result = _run(project, monkeypatch, [1])

    assert "combined" not in result


@pytest.mark.parametrize(
    ("damage", "outcome"),
    [
        (lambda path: path.unlink(), "missing"),
        (lambda path: path.write_bytes(b"tampered"), "mismatched"),
    ],
    ids=["missing", "mismatched"],
)
def test_a_batch_with_untrustworthy_evidence_is_left_out_and_never_counted_as_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: Any, outcome: str
) -> None:
    project = _project(tmp_path)
    first, second, first_attempt, _ = _two_batches(project, monkeypatch)
    damage(evidence_file(first_attempt, first["outputs"][0]))
    named = [first["batch_id"], second["batch_id"]]

    result = _run(project, monkeypatch, [7], combine=named)

    combined = result["combined"]
    assert combined["sources"] == [second["batch_id"], result["batch_id"]]
    assert combined["excluded"] == [
        {"batch_id": first["batch_id"], "reason": "evidence", "outcome": outcome}
    ]
    median, count = combined["summaries"]
    assert (median["value"], median["total"], median["available"], median["missing"]) == (
        5.0,
        3,
        2,
        1,
    )
    assert (count["value"], count["total"]) == (2, 3)
    assert [s["source"] for s in median["by_source"]] == [second["batch_id"], result["batch_id"]]


def test_the_combined_view_changes_and_stores_no_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    first, second, _, _ = _two_batches(project, monkeypatch)
    before = output_snapshot(project)

    result = _run(project, monkeypatch, [7], combine=[first["batch_id"], second["batch_id"]])

    after = output_snapshot(project)
    assert {path: data for path, data in after.items() if path in before} == before
    assert len(batch_files(project)) == 3
    assert all(b"combined" not in data for path, data in after.items() if path.endswith("batch.json"))
    assert result["combined"]["sources"][-1] == result["batch_id"]


@pytest.mark.parametrize(
    ("combine", "path", "code"),
    [
        (["batch-nope"], "combine[0]", "ID_UNKNOWN"),
        ("same-twice", "combine[1]", "FIELD_COMBINATION"),
        ("not-a-list", "combine", "FIELD_TYPE"),
        ([1], "combine", "FIELD_TYPE"),
    ],
)
def test_a_combine_that_names_no_batch_refuses_before_any_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, combine: Any, path: str, code: str
) -> None:
    project = _project(tmp_path)
    first = _run(project, monkeypatch, [1])
    if combine == "same-twice":
        combine = [first["batch_id"], first["batch_id"]]
    elif combine == "not-a-list":
        combine = first["batch_id"]
    executed = Counter.calls.count("execute")
    before = output_snapshot(project)

    failure = error(run(project, {"combine": combine}), 1)

    assert (failure["code"], failure["category"], failure["stage"]) == (
        "INVALID_REQUEST",
        "refusal",
        "input",
    )
    (field_error,) = failure["details"]["errors"]
    assert (field_error["path"], field_error["code"]) == (path, code)
    assert Counter.calls.count("execute") == executed
    assert output_snapshot(project) == before


def test_a_batch_of_another_revision_is_not_a_batch_at_this_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = {"clo/manifest.json": manifest(ref(Counter)), "clo/rubric.json": RUBRIC}
    project, (first_revision, second_revision) = project_history(
        tmp_path, [{**files, "a.txt": "1"}, {**files, "a.txt": "2"}]
    )
    elsewhere = _run(project, monkeypatch, [1], at=first_revision)

    failure = error(
        run(project, {"at": second_revision, "combine": [elsewhere["batch_id"]]}), 1
    )

    (field_error,) = failure["details"]["errors"]
    assert (field_error["path"], field_error["code"]) == ("combine[0]", "ID_UNKNOWN")


def test_combine_given_by_flag_and_by_request_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(tmp_path)
    first = _run(project, monkeypatch, [1])

    failure = error(
        clo(project, "run", "--combine", first["batch_id"], request={"combine": [first["batch_id"]]}),
        1,
    )

    (field_error,) = failure["details"]["errors"]
    assert (field_error["path"], field_error["code"]) == ("combine", "FIELD_VALUE")
