"""``clo history`` and ``clo show`` read recorded iterations from the project folder alone: newest
first in pages of 20, every recorded fact as stored, offline, after a move, and with a named
`FAILED` for a damaged record (slice 395; R2, R3, R5, R6). Cards are written through the store
writer and read back through the CLI."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from clo.models.caller import Answer, Edit, Reduction, Run, Sample, Summary, UnavailableAnswer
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


@pytest.fixture(autouse=True)
def site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    site = tmp_path / "site"
    install_plugin(site, monkeypatch)
    return site


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return start_project(tmp_path)


def _ids(result) -> list[str]:  # noqa: ANN001
    assert result.exit_code == 0, result.stderr
    return [item["id"] for item in json.loads(result.stdout)["items"]]


def test_a_completed_change_is_shown_with_its_run_facts_and_edit(
    folder: Path, tmp_path: Path
) -> None:
    iteration = accept(
        folder,
        0,
        context="evening",
        inputs={"images": ["/elsewhere/a.png"]},
        summaries=[Summary(summary_id="s1", question_id="q1", operation="count")],
    )
    record_candidate(folder, iteration, make_candidate(tmp_path / "candidate"))
    run = Run(
        id="r1",
        state="finished",
        phase="recording",
        output_dir="outputs/r1",
        requested=2,
        realized=2,
        file_count=2,
        samples=[Sample(number=1, files=["a.png"]), Sample(number=2, files=["b.png"])],
        answers=[
            Answer(question="q1", file="a.png", value=False),
            UnavailableAnswer(question="q1", file="b.png", unavailable="unreadable"),
        ],
        summaries=[Reduction(summary_id="s1", value=1, total=2, available=1, missing=1)],
        usage=[],
        error=None,
    )
    update(
        folder,
        iteration,
        request="Make it warmer",
        reason="warmth reads well",
        change=Edit(summary="Warm the palette", diff="-cold\n+warm\n"),
        repairs=["removed a trailing space"],
        runs=[run],
        combined=run.summaries,
        phase="recording",
        state="finished",
        ended_at=at(4),
        lesson="warmth helps",
    )

    shown = show(folder, iteration)

    assert shown.exit_code == 0, shown.stderr
    card = json.loads(shown.stdout)
    assert card["id"] == iteration and card["kind"] == "iteration"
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
    assert [(r["id"], r["state"], r["realized"]) for r in card["runs"]] == [("r1", "finished", 2)]
    (reported,) = card["runs"]
    assert [sample["files"] for sample in reported["samples"]] == [["a.png"], ["b.png"]]
    answered, missing = reported["answers"]
    assert answered["value"] is False
    assert missing["unavailable"] == "unreadable"
    assert card["combined"] == reported["summaries"] == [run.summaries[0].model_dump()]
    artifact = Path(card["artifact"])
    assert artifact.is_absolute()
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
    assert cards[third]["previous"] == first
    assert cards[failed]["state"] == "failed" and cards[failed]["error"] == "Check objected"
    assert cards[failed]["change"] == {"summary": None, "diff": "-a\n+b\n"}
    assert (listed["branch"], listed["page"], listed["next_page"]) == ("main", 1, None)
    failed_card = json.loads(show(folder, failed).stdout)
    assert failed_card["change"]["diff"] == "-a\n+b\n"


def test_an_open_card_shows_a_null_end_time_until_it_ends(folder: Path) -> None:
    first = accept(folder, 0)
    update(folder, first, state="finished", ended_at=at(1))
    iteration = accept(folder, 5, previous=first)

    open_card = json.loads(show(folder, iteration).stdout)
    update(folder, iteration, state="stopped", ended_at=at(9))
    closed_card = json.loads(show(folder, iteration).stdout)

    assert open_card["ended_at"] is None and open_card["state"] == "running"
    assert open_card["started_at"] == "2026-12-28T14:05:00Z"
    assert closed_card["ended_at"] == "2026-12-28T14:09:00Z"
    for stable in ("id", "previous", "branch", "started_at", "plugin"):
        assert closed_card[stable] == open_card[stable]
    assert open_card["previous"] == first
    assert json.loads(show(folder, first).stdout)["previous"] is None


def test_history_pages_newest_first_and_ends_with_a_null_next_page(folder: Path) -> None:
    total = 2 * PAGE_SIZE + 5
    newest_first = [accept(folder, number) for number in range(total)][::-1]

    first = json.loads(history(folder).stdout)
    second = json.loads(history(folder, page=2).stdout)
    last = json.loads(history(folder, page=3).stdout)

    assert [i["id"] for i in first["items"]] == newest_first[:PAGE_SIZE]
    assert [i["id"] for i in second["items"]] == newest_first[PAGE_SIZE : 2 * PAGE_SIZE]
    assert [i["id"] for i in last["items"]] == newest_first[2 * PAGE_SIZE :]
    assert (first["page"], first["next_page"]) == (1, 2)
    assert (second["page"], second["next_page"]) == (2, 3)
    assert (last["page"], last["next_page"]) == (3, None)


def test_later_source_edits_stay_out_of_the_other_branch(folder: Path, tmp_path: Path) -> None:
    add_branch(folder, "alt")
    chosen = accept(folder, 0)
    record_candidate(folder, chosen, make_candidate(tmp_path / "chosen"))
    update(folder, chosen, state="finished", ended_at=at(1))
    branched = accept(folder, 2, branch="alt", previous=chosen)
    later = accept(folder, 3, previous=chosen)
    update(folder, later, request="a later edit on the source branch")

    assert _ids(history(folder)) == [later, chosen]
    other = _ids(history(folder, "alt"))
    assert branched in other and later not in other
    assert json.loads(show(folder, branched).stdout)["previous"] == chosen


def test_current_is_null_until_a_request_moves_it_and_the_initial_artifact_stays_the_basis(
    tmp_path: Path,
) -> None:
    from clo.core import iteration_store

    original = tmp_path / "document.txt"
    original.write_text("original\n")
    folder = start_project(tmp_path, original)
    before = json.loads(status(folder).stdout)
    first = accept(folder, 0)
    record_candidate(folder, first, make_candidate(tmp_path / "candidate"))

    assert current_of(folder) is None
    assert Path(before["initial_artifact"]).read_text() == "original\n"

    update(folder, first, state="finished", ended_at=at(1))
    iteration_store.set_current(folder, "main", first)
    failed = accept(folder, 2, previous=first)
    update(folder, failed, change=Edit(diff="-a\n+b\n"), state="failed", ended_at=at(3))
    assert current_of(folder) == first
    accept(folder, 4, previous=first)

    assert current_of(folder) == first
    assert json.loads(status(folder).stdout)["initial_artifact"] == before["initial_artifact"]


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

    assert json.loads(show(folder, iteration).stdout) == before
    assert (export / "document.txt").read_text() == "my edit\n"
    assert (record / "document.txt").read_text() == "candidate\n"

    shutil.rmtree(export)

    assert (record / "document.txt").read_text() == "candidate\n"
    assert current_of(folder) == iteration
    shown = json.loads(show(folder, iteration).stdout)
    assert shown == before
    assert (export / "document.txt").read_text() == "candidate\n"

    shutil.rmtree(export)
    (item,) = json.loads(history(folder).stdout)["items"]

    assert item == before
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
    watch = Path(json.loads(project.stdout)["watch"])
    assert watch.is_absolute() and watch.exists() and new.resolve() in watch.resolve().parents
    assert card["plugin"] == PLUGIN_AT_THE_TIME.model_dump()
    for record in [new / "project.json", *(new / "iterations").glob("*.json")]:
        assert str(old) not in record.read_text()
        assert str(tmp_path) not in record.read_text()
    assert iteration_store.export_artifact(new, iteration) == artifact


def test_a_damaged_card_is_failed_naming_its_file_for_show_and_history(folder: Path) -> None:
    first = accept(folder, 0)
    damaged = accept(folder, 1)
    card_file(folder, damaged).write_text('{"id": "' + damaged + '", "branch": "ma')

    shown = error_of(show(folder, damaged))
    listed = error_of(history(folder))

    for error in (shown, listed):
        assert error["code"] == "FAILED"
        assert card_file(folder, damaged).name in str(error["message"])
    assert json.loads(show(folder, first).stdout)["id"] == first
