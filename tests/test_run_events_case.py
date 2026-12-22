"""``--events`` decides by file identity, so a differently cased path cannot reach protected files.

On a case-insensitive filesystem a path spelled with other letter case opens the same file as the
protected one. Each test skips on a case-sensitive filesystem, where those spellings name other
files.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.plugin_support import (
    OUTPUT_PATH,
    RecordingPlugin,
    clo,
    document,
    error,
    make_project,
    ref,
)


class Plugin(RecordingPlugin):
    pass


def _skip_unless_case_insensitive(tmp_path: Path) -> None:
    probe = tmp_path / "caseprobe.tmp"
    probe.write_text("x")
    if not (tmp_path / "CASEPROBE.TMP").exists():
        pytest.skip("the filesystem is case-sensitive, so a recased path names another file")


def _refused(project: Path, path: Path) -> None:
    before = path.read_bytes()
    failure = error(clo(project, "run", "--events", str(path)), 1)
    assert (failure["code"], failure["stage"]) == ("INVALID_REQUEST", "input")
    assert [(e["path"], e["code"]) for e in failure["details"]["errors"]] == [
        ("events", "FIELD_VALUE")
    ]
    assert path.read_bytes() == before


def test_a_recased_clo_directory_does_not_reach_evidence(tmp_path: Path) -> None:
    _skip_unless_case_insensitive(tmp_path)
    project = make_project(tmp_path, ref(Plugin), files={"src/a.txt": "tracked"})
    document(clo(project, "run"))
    evidence = Plugin.seen["execute"].evidence_dir / OUTPUT_PATH
    relative = evidence.resolve().relative_to(project.resolve())
    recased = project.resolve() / Path(*relative.parts).as_posix().replace("clo/", "CLO/", 1)

    _refused(project, recased)


def test_recased_output_and_evidence_directories_do_not_reach_evidence(tmp_path: Path) -> None:
    _skip_unless_case_insensitive(tmp_path)
    project = make_project(tmp_path, ref(Plugin), files={"src/a.txt": "tracked"})
    document(clo(project, "run"))
    evidence = (Plugin.seen["execute"].evidence_dir / OUTPUT_PATH).resolve()
    relative = evidence.relative_to(project.resolve()).as_posix()
    recased = project.resolve() / relative.replace("/output/", "/Output/", 1).replace(
        "/evidence/", "/EVIDENCE/", 1
    )

    _refused(project, recased)


def test_a_recased_tracked_file_is_refused(tmp_path: Path) -> None:
    _skip_unless_case_insensitive(tmp_path)
    project = make_project(tmp_path, ref(Plugin), files={"t.txt": "tracked"})

    _refused(project, project.resolve() / "T.txt")
