"""The store writer records iterations and their artifacts and decides no lifecycle (slice 395; R1,
R4). Cards are checked as written files under ``iterations/<id>.json`` and artifact copies under
``artifacts/<id>/<name>`` and ``exports/<id>/<name>`` (docs/architecture.md)."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from clo.core import iteration_store
from clo.models.caller import Edit
from clo.models.project import IterationUpdate
from tests.iteration_support import (
    PLUGIN_AT_THE_TIME,
    T0,
    accept,
    add_branch,
    assignment,
    at,
    card_file,
    current_of,
    make_candidate,
    record_candidate,
    show,
    start_project,
    status,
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


def test_accepted_iterations_get_sequential_ids_with_their_basis_and_an_open_card(
    folder: Path,
) -> None:
    first = accept(folder, 0)
    second = accept(folder, 5, previous=first)

    assert (first, second) == ("i1", "i2")
    card = _card(folder, second)
    assert card["id"] == "i2"
    assert card["previous"] == "i1"
    assert card["started_at"] == "2026-12-28T14:05:00Z"
    assert card["ended_at"] is None
    assert card["state"] == "running"
    assert card["branch"] == "main"
    assert card["plugin"] == PLUGIN_AT_THE_TIME.model_dump()
    assert _card(folder, first)["previous"] is None


def test_a_refused_acceptance_assigns_no_id(folder: Path) -> None:
    with pytest.raises(iteration_store.UnknownIterationError):
        accept(folder, 0, previous="i7")
    with pytest.raises(iteration_store.UnknownBranchError):
        accept(folder, 0, branch="nowhere")

    assert accept(folder, 1) == "i1"


def test_ids_are_not_reused_after_a_crash_between_assigning_and_writing_a_card(
    folder: Path,
) -> None:
    accept(folder, 0)
    card_file(folder, "i1").unlink()

    assert accept(folder, 1) == "i2"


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


def test_a_file_candidate_is_recorded_and_exported_by_its_own_name(
    folder: Path, tmp_path: Path
) -> None:
    candidate = tmp_path / "poster.txt"
    candidate.write_bytes(bytes(range(256)))
    iteration = accept(folder, 0)

    export = record_candidate(folder, iteration, candidate)

    assert export == folder.resolve() / "exports" / iteration / "poster.txt"
    assert (folder / "artifacts" / iteration / "poster.txt").read_bytes() == bytes(range(256))
    assert export.read_bytes() == bytes(range(256))


def test_a_deleted_export_is_recreated_from_the_record_and_an_edited_one_is_left_alone(
    folder: Path, tmp_path: Path
) -> None:
    iteration = accept(folder, 0)
    export = record_candidate(folder, iteration, make_candidate(tmp_path / "candidate"))
    (export / "document.txt").write_text("my edit\n")

    assert iteration_store.export_artifact(folder, iteration) == export
    assert (export / "document.txt").read_text() == "my edit\n"

    shutil.rmtree(export)

    assert iteration_store.export_artifact(folder, iteration) == export
    assert _tree(export) == _tree(folder / "artifacts" / iteration / "candidate")
    assert (export / "document.txt").read_text() == "candidate\n"


def test_the_initial_artifact_export_is_recreated_from_its_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_plugin(tmp_path / "site", monkeypatch)
    original = tmp_path / "document.txt"
    original.write_text("original\n")
    folder = start_project(tmp_path, original)
    export = folder.resolve() / "exports" / "initial" / "document.txt"
    export.unlink()

    assert iteration_store.export_artifact(folder, "initial") == export
    assert export.read_text() == "original\n"


def test_a_copy_that_fails_leaves_nothing_behind_and_the_record_can_be_retried(
    folder: Path, tmp_path: Path
) -> None:
    broken = make_candidate(tmp_path / "broken")
    (broken / "dangling.txt").symlink_to(tmp_path / "missing.txt")
    iteration = accept(folder, 0)

    with pytest.raises(iteration_store.ArtifactCopyError) as failure:
        record_candidate(folder, iteration, broken)

    assert "dangling.txt" in str(failure.value)
    assert not (folder / "artifacts").exists() or list((folder / "artifacts").iterdir()) == []
    assert not (folder / "exports").exists() or list((folder / "exports").iterdir()) == []
    assert _card(folder, iteration)["artifact"] is None
    assert show(folder, iteration).exit_code == 0
    export = record_candidate(folder, iteration, make_candidate(tmp_path / "good"))
    assert (export / "document.txt").read_text() == "candidate\n"


def test_an_artifact_is_recorded_once_and_the_record_is_never_replaced(
    folder: Path, tmp_path: Path
) -> None:
    iteration = accept(folder, 0)
    record_candidate(folder, iteration, make_candidate(tmp_path / "first", "first\n"))

    with pytest.raises(iteration_store.ArtifactAlreadyRecordedError):
        record_candidate(folder, iteration, make_candidate(tmp_path / "second", "second\n"))

    assert (folder / "artifacts" / iteration / "first" / "document.txt").read_text() == "first\n"
    assert not (folder / "artifacts" / iteration / "second").exists()


def test_recording_for_an_unknown_iteration_is_refused_and_writes_nothing(
    folder: Path, tmp_path: Path
) -> None:
    with pytest.raises(iteration_store.UnknownIterationError):
        record_candidate(folder, "i3", make_candidate(tmp_path / "candidate"))

    assert not (folder / "artifacts").exists() or list((folder / "artifacts").iterdir()) == []


def test_updating_a_card_changes_only_the_fields_supplied(folder: Path) -> None:
    iteration = accept(folder, 0, context="warm light")
    update(folder, iteration, request="Make it warmer", phase="checking", repairs=["trailing space"])
    update(folder, iteration, error="boom")

    update(folder, iteration, error=None, lesson="warmth reads well")

    card = _card(folder, iteration)
    assert card["request"] == "Make it warmer"
    assert card["phase"] == "checking"
    assert card["repairs"] == ["trailing space"]
    assert card["error"] is None
    assert card["lesson"] == "warmth reads well"
    assert card["context"] == "warm light"
    assert (card["id"], card["started_at"], card["previous"]) == ("i1", "2026-12-28T14:00:00Z", None)


def test_an_edit_that_never_passed_check_is_retained_with_its_diff_and_no_artifact(
    folder: Path,
) -> None:
    iteration = accept(folder, 0)

    update(
        folder,
        iteration,
        change=Edit(summary="Warm the palette", diff="--- a\n+++ b\n@@\n-cold\n+warm\n"),
        state="failed",
        phase="checking",
        ended_at=at(3),
        error="Check objected: palette too saturated",
    )

    card = _card(folder, iteration)
    assert card["change"] == {"summary": "Warm the palette", "diff": "--- a\n+++ b\n@@\n-cold\n+warm\n"}
    assert card["artifact"] is None
    assert card["state"] == "failed"
    assert card["ended_at"] == "2026-12-28T14:03:00Z"
    assert not (folder / "artifacts").exists() or list((folder / "artifacts").iterdir()) == []


def test_an_open_card_has_no_end_time_and_a_closed_card_has_one(folder: Path) -> None:
    iteration = accept(folder, 0)

    with pytest.raises(iteration_store.InvalidUpdateError):
        update(folder, iteration, ended_at=at(1))
    with pytest.raises(iteration_store.InvalidUpdateError):
        update(folder, iteration, state="finished")

    assert _card(folder, iteration)["state"] == "running"
    assert _card(folder, iteration)["ended_at"] is None
    update(folder, iteration, state="stopped", ended_at=at(2))
    assert _card(folder, iteration)["ended_at"] == "2026-12-28T14:02:00Z"


def test_updating_an_unknown_iteration_is_refused(folder: Path) -> None:
    with pytest.raises(iteration_store.UnknownIterationError):
        iteration_store.update_iteration(folder, "i1", IterationUpdate(lesson="x"))


def test_current_moves_only_on_request_and_never_when_a_card_is_accepted_or_recorded(
    folder: Path, tmp_path: Path
) -> None:
    first = accept(folder, 0)
    record_candidate(folder, first, make_candidate(tmp_path / "candidate"))
    update(folder, first, state="finished", ended_at=at(1))
    assert current_of(folder) is None

    iteration_store.set_current(folder, "main", first)
    second = accept(folder, 2, previous=first)

    assert current_of(folder) == "i1"
    iteration_store.set_current(folder, "main", second)
    assert current_of(folder) == "i2"


def test_a_refused_current_change_leaves_the_branch_as_it_was(folder: Path) -> None:
    first = accept(folder, 0)
    add_branch(folder, "alt")
    iteration_store.set_current(folder, "main", first)

    with pytest.raises(iteration_store.UnknownIterationError):
        iteration_store.set_current(folder, "main", "i9")
    with pytest.raises(iteration_store.UnknownBranchError):
        iteration_store.set_current(folder, "nowhere", first)

    assert current_of(folder) == "i1"
    assert current_of(folder, "alt") is None


def test_writes_keep_the_root_record_and_the_initial_artifact_basis_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_plugin(tmp_path / "site", monkeypatch)
    original = tmp_path / "document.txt"
    original.write_text("original\n")
    folder = start_project(tmp_path, original)
    before = json.loads(status(folder).stdout)

    first = accept(folder, 0)
    record_candidate(folder, first, make_candidate(tmp_path / "candidate"))

    after = json.loads(status(folder).stdout)
    assert after == before
    assert after["initial_artifact"].endswith("exports/initial/document.txt")
    assert after["branches"][0]["current"] is None


def test_leftovers_of_an_interrupted_write_do_not_make_the_project_unreadable(
    folder: Path, tmp_path: Path
) -> None:
    first = accept(folder, 0)
    record_candidate(folder, first, make_candidate(tmp_path / "candidate"))
    (folder / "iterations" / "i2.json.tmp").write_text('{"id": "i2", "sta')
    (folder / "project.json.tmp").write_text('{"project": "pos')

    assert status(folder).exit_code == 0
    assert show(folder, first).exit_code == 0
    assert accept(folder, 1) == "i2"
    assert os.path.exists(card_file(folder, "i2"))
    assert json.loads(show(folder, "i2").stdout)["id"] == "i2"
    assert json.loads(show(folder, first).stdout)["started_at"] == T0.isoformat().replace(
        "+00:00", "Z"
    )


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
