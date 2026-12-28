"""An installed plugin with a missing dependency explains its failure."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from clo.cli.app import app
from tests.plugin_support import MODULE, PLUGIN_ID, install_plugin

cli = CliRunner(mix_stderr=False)

IMPORT_CAUSE = "no_such_dependency_for_the_plugin"
_FAILS_TO_IMPORT = f"import {IMPORT_CAUSE}\n\n\nclass MinimalPlugin:\n    pass\n"


def _start_with(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str):  # noqa: ANN202
    site = tmp_path / "site"
    install_plugin(site, monkeypatch)
    (site / f"{MODULE}.py").write_text(source)
    folder = tmp_path / "poster"
    request = tmp_path / "start-request.json"
    request.write_text(json.dumps({"folder": str(folder), "name": "poster", "plugin": PLUGIN_ID}))
    done = cli.invoke(app, ["start", "--request", str(request), "--output", "json"])
    return done, folder


def _assert_caller_error(done, folder: Path, cause: str) -> None:  # noqa: ANN001
    assert done.exit_code == 1
    assert "Traceback" not in done.stderr
    assert done.exception is None or isinstance(done.exception, SystemExit)
    error = json.loads(done.stderr)
    assert error["code"] == "INVALID_REQUEST"
    assert [f["field"] for f in error["fields"]] == ["plugin"]
    assert cause in error["message"]
    assert not folder.exists() or list(folder.iterdir()) == []


def test_start_reports_a_plugin_whose_entry_point_fails_to_import(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    done, folder = _start_with(tmp_path, monkeypatch, _FAILS_TO_IMPORT)

    _assert_caller_error(done, folder, IMPORT_CAUSE)
