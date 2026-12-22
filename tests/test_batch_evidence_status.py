"""``evidence_status`` of a stored batch is read from the evidence on every call (R1, G2).

The red tests in ``test_run_batches`` and ``test_show_batches`` reach ``ok``, ``missing`` and
``mismatched``. These regressions reach the outcomes they do not: an evidence file that cannot be
read, one whose digest names an algorithm other than ``sha256``, and one whose path leaves the
attempt directory. Each batch is written by a real ``clo run`` and then altered on disk or in its
record, as evidence can be after the write.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from clo.core.batches import batches_at, entry_of
from tests.plugin_support import (
    RecordingPlugin,
    document,
    evidence_file,
    make_project,
    ref,
    run,
    run_directory,
)


class Plugin(RecordingPlugin):
    pass


def _status(project: Path, result: dict[str, object]) -> str:
    (batch,) = batches_at(project, str(result["at"]))
    return entry_of(project, batch).evidence_status


def _recorded_run(tmp_path: Path) -> tuple[Path, dict[str, object], Path]:
    project = make_project(tmp_path, ref(Plugin))
    result = document(run(project))
    run_dir = run_directory(project, str(result["run_id"]))
    attempt = next((run_dir / "evidence").iterdir())
    return project, result, evidence_file(attempt, result["outputs"][0])  # type: ignore[index]


def _rewrite_record(project: Path, result: dict[str, object], change: object) -> None:
    path = run_directory(project, str(result["run_id"])) / "batch.json"
    record = json.loads(path.read_text())
    change(record["outputs"][0]["evidence"])  # type: ignore[operator]
    path.write_text(json.dumps(record))


def test_untouched_evidence_is_ok(tmp_path: Path) -> None:
    project, result, _ = _recorded_run(tmp_path)

    assert _status(project, result) == "ok"


@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0, reason="needs a file permission to be enforced"
)
def test_evidence_that_cannot_be_read_is_unreadable(tmp_path: Path) -> None:
    project, result, evidence = _recorded_run(tmp_path)
    evidence.chmod(0)
    try:
        assert _status(project, result) == "unreadable"
    finally:
        evidence.chmod(0o644)


def test_evidence_that_is_a_directory_is_unreadable(tmp_path: Path) -> None:
    project, result, evidence = _recorded_run(tmp_path)
    evidence.unlink()
    evidence.mkdir()

    assert _status(project, result) == "unreadable"


def test_an_evidence_path_that_leaves_the_attempt_directory_is_unreadable(tmp_path: Path) -> None:
    project, result, _ = _recorded_run(tmp_path)
    outside = run_directory(project, str(result["run_id"])) / "outside.txt"
    outside.write_bytes(b"hello")
    _rewrite_record(project, result, lambda evidence: evidence.update(path="../../outside.txt"))

    assert _status(project, result) == "unreadable"


def test_a_digest_of_another_algorithm_is_unsupported(tmp_path: Path) -> None:
    project, result, _ = _recorded_run(tmp_path)
    _rewrite_record(project, result, lambda evidence: evidence.update(digest="md5:" + "0" * 32))

    assert _status(project, result) == "unsupported"


def test_a_missing_file_is_missing_even_when_the_digest_is_unsupported(tmp_path: Path) -> None:
    project, result, evidence = _recorded_run(tmp_path)
    evidence.unlink()
    _rewrite_record(project, result, lambda evidence: evidence.update(digest="md5:" + "0" * 32))

    assert _status(project, result) == "missing"


def _tamper_identity(project: Path, result: dict[str, object], **change: str) -> Path:
    path = run_directory(project, str(result["run_id"])) / "batch.json"
    record = json.loads(path.read_text())
    record.update(change)
    path.write_text(json.dumps(record))
    return Path(record["outputs"][0]["evidence"]["path"])


def test_an_attempt_id_that_leaves_the_evidence_directory_is_unreadable(tmp_path: Path) -> None:
    project, result, evidence = _recorded_run(tmp_path)
    relative = _tamper_identity(project, result, attempt_id="../../../../..")
    landing = (
        run_directory(project, str(result["run_id"])) / "evidence" / "../../../../.."
    ).resolve()
    (landing / relative).parent.mkdir(parents=True, exist_ok=True)
    (landing / relative).write_bytes(evidence.read_bytes())

    assert _status(project, result) == "unreadable"


def test_a_run_id_that_names_another_directory_is_unreadable(tmp_path: Path) -> None:
    project, result, evidence = _recorded_run(tmp_path)
    attempt = evidence.relative_to(run_directory(project, str(result["run_id"]))).parts[1]
    relative = _tamper_identity(project, result, run_id="../..")
    landing = (project / "clo" / "output" / ".." / ".." / "evidence" / attempt).resolve()
    (landing / relative).parent.mkdir(parents=True, exist_ok=True)
    (landing / relative).write_bytes(evidence.read_bytes())

    assert _status(project, result) == "unreadable"
