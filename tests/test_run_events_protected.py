"""``--events`` never modifies earlier evidence (R1, G2, story criterion 4).

A path that names a file under any ``clo/output/*/evidence/``, a recorded ``batch.json`` or a file
Git tracks is refused before the project is held, like a path ``clo`` cannot append to. Any other
file, including an earlier run's event file, is still appended to.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.plugin_support import (
    OUTPUT_PATH,
    RecordingPlugin,
    batch_files,
    clo,
    document,
    error,
    event_lines,
    make_project,
    ref,
)


class Plugin(RecordingPlugin):
    pass


def _project_with_a_run(tmp_path: Path) -> tuple[Path, dict[str, object]]:
    project = make_project(tmp_path, ref(Plugin), files={"src/a.txt": "tracked"})
    result = document(clo(project, "run"))
    return project, result


def _targets(project: Path, tmp_path: Path) -> dict[str, Path]:
    evidence = Plugin.seen["execute"].evidence_dir / OUTPUT_PATH
    link = tmp_path / "through-a-link.jsonl"
    link.symlink_to(evidence)
    return {
        "evidence": evidence,
        "evidence-through-a-symlink": link,
        "batch": batch_files(project)[0],
        "tracked-manifest": project / "clo" / "manifest.json",
        "tracked-source": project / "src" / "a.txt",
    }


@pytest.mark.parametrize(
    "target",
    ["evidence", "evidence-through-a-symlink", "batch", "tracked-manifest", "tracked-source"],
)
def test_events_naming_earlier_evidence_or_a_tracked_file_is_refused_and_changes_nothing(
    tmp_path: Path, target: str
) -> None:
    project, _ = _project_with_a_run(tmp_path)
    path = _targets(project, tmp_path)[target]
    before = path.read_bytes()
    runs_before = sorted(p.name for p in (project / "clo" / "output").iterdir())

    failure = error(clo(project, "run", "--events", str(path)), 1)

    assert (failure["code"], failure["stage"]) == ("INVALID_REQUEST", "input")
    assert [(e["path"], e["code"]) for e in failure["details"]["errors"]] == [
        ("events", "FIELD_VALUE")
    ]
    assert path.read_bytes() == before
    assert sorted(p.name for p in (project / "clo" / "output").iterdir()) == runs_before
    assert not (project / ".clo-worktrees" / "active.json").exists()


def test_an_earlier_runs_event_file_is_still_appended_to(tmp_path: Path) -> None:
    project, first = _project_with_a_run(tmp_path)
    earlier = project / "clo" / "output" / str(first["run_id"]) / "events.jsonl"
    before = earlier.read_text()

    second = document(clo(project, "run", "--events", str(earlier)))

    assert earlier.read_text().startswith(before)
    assert {line["run_id"] for line in event_lines(earlier)} == {first["run_id"], second["run_id"]}
