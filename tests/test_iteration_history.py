"""``clo history`` and ``clo show`` read recorded iterations from the project folder alone: newest
first in pages of 20, every recorded fact as stored, offline, after a move, and with a named
`FAILED` for a damaged record (slice 395; R2, R3, R5, R6). Cards are written through the store
writer and read back through the CLI."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from clo.models.caller import Edit
from tests.iteration_support import (
    PLUGIN_AT_THE_TIME,
    accept,
    add_branch,
    at,
    card_file,
    current_of,
    error_of,
    history,
    make_candidate,
    record_candidate,
    show,
    start_project,
    status,
    update,
)
from tests.plugin_support import install_plugin, uninstall_plugin

PAGE_SIZE = 20
MALFORMED_IDS = ["", "x1", "i0", "i01", "i-1", "i1/..", "../project", "I1", "iteration-1"]


@pytest.fixture
def site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    site = tmp_path / "site"
    install_plugin(site, monkeypatch)
    return site


@pytest.fixture
def folder(tmp_path: Path, site: Path) -> Path:
    return start_project(tmp_path)


def _ids(result) -> list[str]:  # noqa: ANN001
    assert result.exit_code == 0, result.stderr
    return [item["id"] for item in json.loads(result.stdout)["items"]]


def test_a_recorded_card_is_read_back_with_every_fact_as_stored(
    folder: Path, tmp_path: Path
) -> None:
    iteration = accept(folder, 0, context="evening", inputs={"images": ["/elsewhere/a.png"]})
    record_candidate(folder, iteration, make_candidate(tmp_path / "candidate"))
    update(
        folder,
        iteration,
        request="Make it warmer",
        reason="warmth reads well",
        change=Edit(summary="Warm the palette", diff="-cold\n+warm\n"),
        repairs=["removed a trailing space"],
        phase="recording",
        state="finished",
        ended_at=at(4),
        lesson="warmth helps",
    )

    shown = show(folder, iteration)

    assert shown.exit_code == 0, shown.stderr
    card = json.loads(shown.stdout)
    assert card["id"] == "i1" and card["kind"] == "iteration"
    assert card["branch"] == "main" and card["previous"] is None
    assert card["state"] == "finished" and card["phase"] == "recording"
    assert card["started_at"] == "2026-12-28T14:00:00Z"
    assert card["ended_at"] == "2026-12-28T14:04:00Z"
    assert card["request"] == "Make it warmer" and card["reason"] == "warmth reads well"
    assert card["change"] == {"summary": "Warm the palette", "diff": "-cold\n+warm\n"}
    assert card["repairs"] == ["removed a trailing space"]
    assert card["lesson"] == "warmth helps" and card["error"] is None
    assert card["context"] == "evening"
    assert card["inputs"] == {"images": ["/elsewhere/a.png"]}
    assert [q["question_id"] for q in card["questions"]] == ["q1"]
    assert card["plugin"] == PLUGIN_AT_THE_TIME.model_dump()
    assert card["runs"] == [] and card["actions"] == []
    artifact = Path(card["artifact"])
    assert artifact == folder.resolve() / "exports" / "i1" / "candidate"
    assert (artifact / "document.txt").read_text() == "candidate\n"


def test_cards_that_skip_a_card_without_output_keep_their_recorded_basis(
    folder: Path, tmp_path: Path
) -> None:
    first = accept(folder, 0)
    record_candidate(folder, first, make_candidate(tmp_path / "first"))
    update(folder, first, state="finished", ended_at=at(1))
    failed = accept(folder, 2, previous=first)
    update(
        folder,
        failed,
        change=Edit(diff="-a\n+b\n"),
        state="failed",
        phase="checking",
        ended_at=at(3),
        error="Check objected",
    )
    third = accept(folder, 4, previous=first)

    listed = json.loads(history(folder).stdout)
    cards = {item["id"]: item for item in listed["items"]}

    assert [item["id"] for item in listed["items"]] == [third, failed, first]
    assert cards["i3"]["previous"] == "i1"
    assert cards["i2"]["state"] == "failed" and cards["i2"]["error"] == "Check objected"
    assert cards["i2"]["artifact"] is None
    assert cards["i2"]["change"] == {"summary": None, "diff": "-a\n+b\n"}
    assert (listed["branch"], listed["page"], listed["next_page"]) == ("main", 1, None)
    failed_card = json.loads(show(folder, failed).stdout)
    assert failed_card["artifact"] is None and failed_card["change"]["diff"] == "-a\n+b\n"


def test_an_open_card_shows_a_null_end_time_until_it_ends(folder: Path) -> None:
    iteration = accept(folder, 0)

    open_card = json.loads(show(folder, iteration).stdout)
    update(folder, iteration, state="stopped", ended_at=at(9))
    closed_card = json.loads(show(folder, iteration).stdout)

    assert open_card["ended_at"] is None and open_card["state"] == "running"
    assert closed_card["ended_at"] == "2026-12-28T14:09:00Z"
    assert closed_card["started_at"] == open_card["started_at"]


def test_history_pages_newest_first_and_ends_with_a_null_next_page(folder: Path) -> None:
    total = 2 * PAGE_SIZE + 5
    for number in range(total):
        accept(folder, number)

    first = json.loads(history(folder).stdout)
    second = json.loads(history(folder, page=2).stdout)
    last = json.loads(history(folder, page=3).stdout)

    newest_first = [f"i{n}" for n in range(total, 0, -1)]
    assert [i["id"] for i in first["items"]] == newest_first[:PAGE_SIZE]
    assert [i["id"] for i in second["items"]] == newest_first[PAGE_SIZE : 2 * PAGE_SIZE]
    assert [i["id"] for i in last["items"]] == newest_first[2 * PAGE_SIZE :]
    assert (first["page"], first["next_page"]) == (1, 2)
    assert (second["page"], second["next_page"]) == (2, 3)
    assert (last["page"], last["next_page"]) == (3, None)


def test_a_page_past_the_end_is_an_invalid_request_naming_page(folder: Path) -> None:
    accept(folder, 0)

    past = error_of(history(folder, page=2))
    zero = error_of(history(folder, page=0))

    assert past["code"] == "INVALID_REQUEST"
    assert [f["field"] for f in past["fields"]] == ["page"]
    assert zero["code"] == "INVALID_REQUEST"


def test_a_branch_without_cards_lists_one_empty_page(folder: Path) -> None:
    listed = json.loads(history(folder).stdout)

    assert listed["items"] == [] and listed["next_page"] is None and listed["page"] == 1
    assert error_of(history(folder, page=2))["code"] == "INVALID_REQUEST"


def test_history_lists_only_the_cards_recorded_on_the_branch(folder: Path) -> None:
    add_branch(folder, "alt")
    accept(folder, 0)
    accept(folder, 1, branch="alt")
    accept(folder, 2)

    assert _ids(history(folder)) == ["i3", "i1"]
    assert _ids(history(folder, "alt")) == ["i2"]


def test_an_unknown_branch_is_not_found(folder: Path) -> None:
    error = error_of(history(folder, "nowhere"))

    assert error["code"] == "NOT_FOUND"
    assert "nowhere" in str(error["message"])


def test_an_unknown_or_exploration_id_is_not_found(folder: Path) -> None:
    accept(folder, 0)

    for missing in ("i2", "i99", "e1"):
        error = error_of(show(folder, missing))
        assert error["code"] == "NOT_FOUND"
        assert missing in str(error["message"])


@pytest.mark.parametrize("bad", MALFORMED_IDS)
def test_a_malformed_id_is_an_invalid_request_naming_id(folder: Path, bad: str) -> None:
    error = error_of(show(folder, bad))

    assert error["code"] == "INVALID_REQUEST"
    assert [f["field"] for f in error["fields"]] == ["id"]


def test_history_and_show_outside_a_project_are_not_a_project(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    assert error_of(history(empty))["code"] == "NOT_A_PROJECT"
    assert error_of(show(empty, "i1"))["code"] == "NOT_A_PROJECT"


def test_current_is_null_until_a_request_moves_it_and_the_initial_artifact_stays_the_basis(
    tmp_path: Path, site: Path
) -> None:
    from clo.core import iteration_store

    original = tmp_path / "document.txt"
    original.write_text("original\n")
    folder = start_project(tmp_path, original)
    first = accept(folder, 0)
    record_candidate(folder, first, make_candidate(tmp_path / "candidate"))

    assert current_of(folder) is None
    initial = json.loads(status(folder).stdout)["initial_artifact"]
    iteration_store.set_current(folder, "main", first)
    assert current_of(folder) == "i1"
    assert json.loads(status(folder).stdout)["initial_artifact"] == initial
    assert Path(initial).read_text() == "original\n"


def test_editing_or_deleting_an_export_leaves_the_record_and_current_unchanged(
    folder: Path, tmp_path: Path
) -> None:
    from clo.core import iteration_store

    iteration = accept(folder, 0)
    record_candidate(folder, iteration, make_candidate(tmp_path / "candidate"))
    iteration_store.set_current(folder, "main", iteration)
    before = json.loads(show(folder, iteration).stdout)
    export = Path(before["artifact"])
    record = folder / "artifacts" / iteration / "candidate"

    (export / "document.txt").write_text("my edit\n")
    shutil.rmtree(export)

    assert (record / "document.txt").read_text() == "candidate\n"
    assert current_of(folder) == "i1"
    assert json.loads(show(folder, iteration).stdout) == before
    iteration_store.export_artifact(folder, iteration)
    assert (export / "document.txt").read_text() == "candidate\n"


def test_everything_answers_after_a_move_and_an_uninstall_with_paths_at_the_new_location(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from clo.core import iteration_store

    original = tmp_path / "document.txt"
    original.write_text("original\n")
    old = start_project(tmp_path, original)
    iteration = accept(folder=old, number=0)
    record_candidate(old, iteration, make_candidate(tmp_path / "candidate"))
    iteration_store.set_current(old, "main", iteration)
    new = tmp_path / "elsewhere" / "poster-moved"
    new.parent.mkdir()
    shutil.move(old, new)
    uninstall_plugin(site, monkeypatch)

    shown = show(new, iteration)
    listed = history(new)
    project = status(new)

    for result in (shown, listed, project):
        assert result.exit_code == 0, result.stderr
    card = json.loads(shown.stdout)
    assert json.loads(listed.stdout)["items"][0] == card
    artifact = Path(card["artifact"])
    assert artifact.is_absolute() and artifact.exists()
    assert new.resolve() in artifact.resolve().parents
    initial = Path(json.loads(project.stdout)["initial_artifact"])
    assert initial.exists() and new.resolve() in initial.resolve().parents
    assert card["plugin"] == PLUGIN_AT_THE_TIME.model_dump()
    for record in [new / "project.json", *(new / "iterations").glob("*.json")]:
        assert str(old) not in record.read_text()
        assert str(tmp_path) not in record.read_text()
    assert iteration_store.export_artifact(new, iteration) == artifact


def test_a_damaged_card_is_failed_naming_its_file_for_show_and_history(folder: Path) -> None:
    accept(folder, 0)
    accept(folder, 1)
    card_file(folder, "i2").write_text('{"id": "i2", "branch": "ma')

    shown = error_of(show(folder, "i2"))
    listed = error_of(history(folder))

    for error in (shown, listed):
        assert error["code"] == "FAILED"
        assert "i2.json" in str(error["message"])
    assert json.loads(show(folder, "i1").stdout)["id"] == "i1"


def test_an_unreadable_card_is_failed_naming_its_file(folder: Path, tmp_path: Path) -> None:
    accept(folder, 0)
    card_file(folder, "i1").unlink()
    card_file(folder, "i1").symlink_to(tmp_path / "gone.json")

    for result in (show(folder, "i1"), history(folder)):
        error = error_of(result)
        assert error["code"] == "FAILED"
        assert "i1.json" in str(error["message"])


def test_a_card_that_names_another_id_is_failed_rather_than_trusted(folder: Path) -> None:
    accept(folder, 0)
    accept(folder, 1)
    card_file(folder, "i2").write_text(card_file(folder, "i1").read_text())

    error = error_of(show(folder, "i2"))

    assert error["code"] == "FAILED"
    assert "i2.json" in str(error["message"])


def test_a_damaged_root_record_is_failed_naming_project_json_for_history_and_show(
    folder: Path,
) -> None:
    accept(folder, 0)
    (folder / "project.json").write_text('{"project": "pos')

    for result in (history(folder), show(folder, "i1"), status(folder)):
        error = error_of(result)
        assert error["code"] == "FAILED"
        assert "project.json" in str(error["message"])


def test_leftovers_of_an_interrupted_write_do_not_make_the_project_unreadable(
    folder: Path, tmp_path: Path
) -> None:
    first = accept(folder, 0)
    record_candidate(folder, first, make_candidate(tmp_path / "candidate"))
    (folder / "iterations" / "i2.json.tmp").write_text('{"id": "i2", "sta')
    (folder / "project.json.tmp").write_text('{"project": "pos')
    (folder / "artifacts" / ".i2.staging").mkdir()

    assert status(folder).exit_code == 0
    assert _ids(history(folder)) == ["i1"]
    assert json.loads(show(folder, first).stdout)["started_at"] == "2026-12-28T14:00:00Z"
    assert error_of(show(folder, "i2"))["code"] == "NOT_FOUND"
