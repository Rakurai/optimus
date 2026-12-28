from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.core.plugin_context import (
    InvalidManifestError,
    PluginContext,
)

MANIFEST_DATA = {
    "id": "test-plugin",
    "name": "Test Plugin",
    "runtime": {"type": "cli", "entrypoint": "python plugin/run.py"},
    "surface": [
        {"id": "prompt.main", "kind": "prompt", "path": "plugin/prompts/main.md"},
    ],
}

POLICY_YAML = """\
objective:
  primary_metric: field_f1
  direction: maximize

stop_conditions:
  max_iterations: 5
"""


def _setup_plugin(root: Path, *, manifest: bool = True, policy: bool = True) -> None:
    clo = root / "clo"
    clo.mkdir(parents=True, exist_ok=True)
    if manifest:
        (clo / "manifest.json").write_text(json.dumps(MANIFEST_DATA))
    if policy:
        (clo / "policy.yaml").write_text(POLICY_YAML)


class TestPluginContextLoad:


    def test_load_invalid_manifest(self, tmp_path: Path) -> None:
        _setup_plugin(tmp_path)
        (tmp_path / "clo" / "manifest.json").write_text("not json")
        with pytest.raises(InvalidManifestError):
            PluginContext.load(tmp_path)

