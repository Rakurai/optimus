"""``clo show --view batches`` accepts the request keys the caller contract spells (R6, O5).

The contract's show row takes ``ref``, ``view``, ``path`` and ``combine``. ``ref``, ``view`` and
``combine`` mean what the argument and flags mean, and a value given both ways is refused with
``FIELD_VALUE`` on that key, as ``clo run`` refuses it. ``path`` belongs to the artifact view, so it
is refused for ``batches`` with a field error naming it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.plugin_support import RecordingPlugin, clo, document, error, make_project, ref, run


class Plugin(RecordingPlugin):
    pass


def _project_with_a_batch(tmp_path: Path) -> tuple[Path, str]:
    project = make_project(tmp_path, ref(Plugin))
    return project, document(run(project))["batch_id"]


def _field_errors(failure: dict[str, Any]) -> list[tuple[str, str]]:
    assert (failure["operation"], failure["code"]) == ("show", "INVALID_REQUEST")
    return [(e["path"], e["code"]) for e in failure["details"]["errors"]]


@pytest.mark.parametrize(
    ("args", "request_document"),
    [
        (["HEAD"], {"view": "batches"}),
        ([], {"ref": "HEAD", "view": "batches"}),
        (["--view", "batches"], {"ref": "HEAD"}),
    ],
    ids=["view-in-request", "ref-and-view-in-request", "ref-in-request"],
)
def test_the_contracts_request_keys_select_the_batches_view(
    tmp_path: Path, args: list[str], request_document: dict[str, Any]
) -> None:
    project, batch_id = _project_with_a_batch(tmp_path)

    result = document(clo(project, "show", *args, request=request_document))

    assert [batch["batch_id"] for batch in result["batches"]] == [batch_id]
    assert "combined" not in result


def test_combine_in_the_request_beside_ref_and_view_returns_the_combined_view(
    tmp_path: Path,
) -> None:
    project, batch_id = _project_with_a_batch(tmp_path)

    result = document(
        clo(project, "show", request={"ref": "HEAD", "view": "batches", "combine": [batch_id]})
    )

    assert result["combined"]["sources"] == [batch_id]


@pytest.mark.parametrize(
    ("args", "request_document", "path"),
    [
        (["HEAD"], {"ref": "HEAD", "view": "batches"}, "ref"),
        (["HEAD", "--view", "batches"], {"view": "batches"}, "view"),
    ],
    ids=["ref-twice", "view-twice"],
)
def test_a_value_given_by_argument_or_flag_and_by_request_key_is_refused(
    tmp_path: Path, args: list[str], request_document: dict[str, Any], path: str
) -> None:
    project, _ = _project_with_a_batch(tmp_path)

    failure = error(clo(project, "show", *args, request=request_document), 1)

    assert _field_errors(failure) == [(path, "FIELD_VALUE")]


@pytest.mark.parametrize(
    ("extra", "path", "code"),
    [({"path": "src/a.txt"}, "path", "FIELD_COMBINATION"), ({"bogus": 1}, "bogus", "FIELD_UNKNOWN")],
    ids=["artifact-only-key", "unknown-key"],
)
def test_a_key_that_means_nothing_for_the_batches_view_is_refused_by_name(
    tmp_path: Path, extra: dict[str, Any], path: str, code: str
) -> None:
    project, _ = _project_with_a_batch(tmp_path)

    failure = error(
        clo(project, "show", request={"ref": "HEAD", "view": "batches", **extra}), 1
    )

    assert _field_errors(failure) == [(path, code)]


def test_a_request_that_names_no_ref_and_is_given_none_is_refused_as_required(
    tmp_path: Path,
) -> None:
    project, _ = _project_with_a_batch(tmp_path)

    failure = error(clo(project, "show", request={"view": "batches"}), 1)

    assert _field_errors(failure) == [("ref", "FIELD_REQUIRED")]


def test_a_view_in_the_request_that_is_not_answered_is_refused_by_name(tmp_path: Path) -> None:
    project, _ = _project_with_a_batch(tmp_path)

    failure = error(clo(project, "show", request={"ref": "HEAD", "view": "diff"}), 1)

    assert _field_errors(failure) == [("view", "FIELD_VALUE")]
