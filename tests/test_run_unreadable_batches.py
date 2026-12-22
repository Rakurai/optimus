"""A batch record that cannot be read is a warning, never a silent skip (issue 324, R2).

Every operation that lists batches reports it: ``clo run``, which lists earlier batches for
continuation, reuse and ``--combine``, and ``clo show --view batches``. The warning is
``infrastructure: could not read clo/output/<run_id>/batch.json`` and the record never contributes samples,
answers or combined sources. The listing is not an error and writes nothing.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, ClassVar

import pytest

from clo.models.plugin import ExecutionRequest, ExecutionResult, FailureFact
from tests.plugin_support import (
    SamplingPlugin,
    batch_files,
    clo,
    document,
    error,
    make_project,
    manifest,
    output_snapshot,
    project_history,
    ref,
    run,
    run_directory,
)


class Plugin(SamplingPlugin):
    pass


class Switchable(SamplingPlugin):
    """Fails like an unavailable service while ``down`` is set, and otherwise samples."""

    down: ClassVar[bool] = False

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        if self.down:
            super(SamplingPlugin, self).execute(request)
            return ExecutionResult(
                failures=[
                    FailureFact(
                        responsibility="infrastructure",
                        kind="service_unavailable",
                        message="The renderer is down.",
                    )
                ]
            )
        return super().execute(request)


def _warning(project: Path, result: dict[str, Any]) -> str:
    return f"infrastructure: could not read clo/output/{result['run_id']}/batch.json"


def _break(project: Path, result: dict[str, Any], how: str) -> None:
    path = run_directory(project, result["run_id"]) / "batch.json"
    if how == "garbage":
        path.write_bytes(b"{ not json")
    elif how == "wrong-shape":
        path.write_text(json.dumps({"batch_id": "x"}))
    else:
        path.unlink()
        path.mkdir()


BREAKAGES = ["garbage", "wrong-shape", "directory"]


@pytest.mark.parametrize("how", BREAKAGES)
def test_a_run_warns_about_an_earlier_unreadable_batch_and_does_not_continue_from_it(
    tmp_path: Path, how: str
) -> None:
    project = make_project(tmp_path, ref(Plugin))
    first = document(run(project, {"count": 2}))
    _break(project, first, how)

    second = document(run(project))

    assert second["warnings"] == [_warning(project, first)]
    assert Plugin.seen["execute"].first_sample_index == 1
    assert [o["sample_id"] for o in second["outputs"]] == ["sample-1"]


def test_a_run_names_every_unreadable_batch_once_and_leaves_the_files_alone(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))
    first = document(run(project))
    second = document(run(project))
    _break(project, first, "garbage")
    _break(project, second, "wrong-shape")
    before = output_snapshot(project)

    third = document(run(project))

    assert sorted(third["warnings"]) == sorted([_warning(project, first), _warning(project, second)])
    after = output_snapshot(project)
    assert {k: v for k, v in before.items() if k.endswith("batch.json")}.items() <= after.items()


def test_a_combine_naming_an_unreadable_batch_is_refused_as_unknown(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))
    first = document(run(project))
    _break(project, first, "garbage")

    failure = error(run(project, {"combine": [first["batch_id"]]}), 1)

    assert failure["code"] == "INVALID_REQUEST"
    assert failure["details"]["errors"][0]["path"] == "combine[0]"
    assert failure["details"]["errors"][0]["code"] == "ID_UNKNOWN"


def test_a_directory_of_a_run_that_ended_in_error_is_not_an_unreadable_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_project(tmp_path, ref(Switchable))
    monkeypatch.setattr(Switchable, "down", True)
    assert error(run(project), 2)["code"] == "INFRASTRUCTURE_UNAVAILABLE"
    assert batch_files(project) == []
    monkeypatch.setattr(Switchable, "down", False)

    assert document(run(project))["warnings"] == []


@pytest.mark.parametrize("how", BREAKAGES)
def test_the_batches_view_warns_and_lists_the_readable_batches(tmp_path: Path, how: str) -> None:
    project = make_project(tmp_path, ref(Plugin))
    first = document(run(project))
    second = document(run(project))
    _break(project, first, how)
    before = output_snapshot(project)

    shown = document(clo(project, "show", "HEAD", "--view", "batches"))

    assert shown["warnings"] == [_warning(project, first)]
    assert [b["batch_id"] for b in shown["batches"]] == [second["batch_id"]]
    assert output_snapshot(project) == before


def test_the_batches_view_of_a_clean_project_has_an_empty_warnings_list(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))
    document(run(project))

    shown = document(clo(project, "show", "HEAD", "--view", "batches"))

    assert shown["warnings"] == []


def test_the_batches_view_reports_an_unreadable_record_whatever_revision_it_lists(
    tmp_path: Path,
) -> None:
    files = {"clo/manifest.json": manifest(ref(Plugin))}
    project, (first_sha, second_sha) = project_history(
        tmp_path, [files, {**files, "notes.txt": "later"}]
    )
    first = document(run(project, {"at": first_sha}))
    _break(project, first, "garbage")

    shown = document(clo(project, "show", second_sha, "--view", "batches"))

    assert shown["batches"] == []
    assert shown["warnings"] == [_warning(project, first)]


def test_a_removed_run_directory_is_not_reported(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Plugin))
    first = document(run(project))
    shutil.rmtree(run_directory(project, first["run_id"]))

    assert document(clo(project, "show", "HEAD", "--view", "batches"))["warnings"] == []
