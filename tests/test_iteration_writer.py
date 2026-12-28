"""The store writer records iterations and their artifacts and decides no lifecycle (slice 395; R1,
R4). Cards are checked as written files under ``iterations/<id>.json`` and artifact copies under
``artifacts/<id>/<name>`` and ``exports/<id>/<name>`` (docs/architecture.md)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.core import iteration_store
from clo.models.caller import Edit
from tests.iteration_support import (
    PLUGIN_AT_THE_TIME,
    accept,
    assignment,
    at,
    card_file,
    make_candidate,
    record_candidate,
    show,
    start_project,
    update,
)
from tests.plugin_support import install_plugin


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    install_plugin(tmp_path / "site", monkeypatch)
    return start_project(tmp_path)


def _card(folder: Path, iteration: str) -> dict[str, object]:
    return json.loads(card_file(folder, iteration).read_text())


def _tree(root: Path) -> dict[str, bytes | None]:
    return {
        str(p.relative_to(root)): p.read_bytes() if p.is_file() else None
        for p in sorted(root.rglob("*"))
    }


def test_the_recorded_copy_and_the_export_are_independent_of_the_candidate_and_each_other(
    folder: Path, tmp_path: Path
) -> None:
    candidate = make_candidate(tmp_path / "candidate")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n")
    (candidate / "link.txt").symlink_to(outside)
    iteration = accept(folder, 0)

    export = record_candidate(folder, iteration, candidate)

    copy = folder / "artifacts" / iteration / "candidate"
    expected = {
        "document.txt": b"candidate\n",
        "link.txt": b"outside\n",
        "src": None,
        "src/extra.txt": b"extra\n",
    }
    assert export == folder.resolve() / "exports" / iteration / "candidate"
    assert _tree(copy) == expected
    assert _tree(export) == expected
    assert not (copy / "link.txt").is_symlink() and not (export / "link.txt").is_symlink()
    assert _card(folder, iteration)["artifact"] == "candidate"
    (export / "document.txt").write_text("edited\n")
    (candidate / "document.txt").write_text("changed later\n")
    outside.unlink()
    assert (copy / "document.txt").read_text() == "candidate\n"
    assert (copy / "link.txt").read_text() == "outside\n"

    file_candidate = tmp_path / "poster.txt"
    file_candidate.write_bytes(bytes(range(256)))
    file_iteration = accept(folder, 1)

    file_export = record_candidate(folder, file_iteration, file_candidate)

    file_copy = folder / "artifacts" / file_iteration / "poster.txt"
    assert file_export == folder.resolve() / "exports" / file_iteration / "poster.txt"
    assert file_copy.read_bytes() == bytes(range(256)) == file_export.read_bytes()
    file_export.write_bytes(b"edited")
    file_candidate.write_bytes(b"changed later")
    assert file_copy.read_bytes() == bytes(range(256))


def test_an_artifact_is_recorded_once_and_the_record_is_never_replaced(
    folder: Path, tmp_path: Path
) -> None:
    iteration = accept(folder, 0)
    record_candidate(folder, iteration, make_candidate(tmp_path / "first", "first\n"))

    with pytest.raises(iteration_store.ArtifactAlreadyRecordedError):
        record_candidate(folder, iteration, make_candidate(tmp_path / "second", "second\n"))

    assert (folder / "artifacts" / iteration / "first" / "document.txt").read_text() == "first\n"
    assert not (folder / "artifacts" / iteration / "second").exists()


def test_updating_a_card_changes_only_the_fields_supplied(folder: Path) -> None:
    iteration = accept(folder, 0, context="warm light")
    update(
        folder, iteration, request="Make it warmer", phase="checking", repairs=["trailing space"]
    )
    update(folder, iteration, error="boom")

    update(folder, iteration, error=None, lesson="warmth reads well")

    card = _card(folder, iteration)
    assert card["request"] == "Make it warmer"
    assert card["phase"] == "checking"
    assert card["repairs"] == ["trailing space"]
    assert card["error"] is None
    assert card["lesson"] == "warmth reads well"
    assert card["context"] == "warm light"
    assert (card["id"], card["started_at"], card["previous"]) == (
        iteration,
        "2026-12-28T14:00:00Z",
        None,
    )


def test_an_edit_that_never_passed_check_is_retained_with_its_diff_and_available_artifact(
    folder: Path, tmp_path: Path
) -> None:
    diff = "--- a\n+++ b\n@@\n-cold\n+warm\n"
    iteration = accept(folder, 0)
    record_candidate(folder, iteration, make_candidate(tmp_path / "candidate"))

    update(
        folder,
        iteration,
        change=Edit(summary="Warm the palette", diff=diff),
        state="failed",
        phase="checking",
        ended_at=at(3),
        error="Check objected: palette too saturated",
    )

    card = json.loads(show(folder, iteration).stdout)
    assert card["change"] == {"summary": "Warm the palette", "diff": diff}
    assert card["state"] == "failed"
    assert card["error"] == "Check objected: palette too saturated"
    assert card["ended_at"] == "2026-12-28T14:03:00Z"
    assert (Path(card["artifact"]) / "document.txt").read_text() == "candidate\n"


def test_an_accepted_assignment_keeps_its_rubric_and_references_as_supplied(
    folder: Path,
) -> None:
    iteration = iteration_store.accept_iteration(
        folder,
        assignment(
            context="evening",
            inputs={"images": ["/elsewhere/a.png", "/elsewhere/b.png"]},
            controls={"seed": 4},
        ),
        previous=None,
        plugin=PLUGIN_AT_THE_TIME,
        started_at=at(0),
    )

    card = _card(folder, iteration)
    assert card["inputs"] == {"images": ["/elsewhere/a.png", "/elsewhere/b.png"]}
    assert card["controls"] == {"seed": 4}
    assert card["sample_count"] == assignment().sample_count
    assert [q["question_id"] for q in card["questions"]] == ["q1"]
