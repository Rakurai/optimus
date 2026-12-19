from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.core.plugin_context import (
    InvalidManifestError,
    PluginContext,
)
from tests.git_helpers import add_and_commit, init_repo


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


class TestLoadFromRevision:
    def test_reads_manifest_and_policy_from_the_revision_not_the_working_tree(
        self, tmp_path: Path
    ) -> None:
        init_repo(tmp_path)
        _setup_plugin(tmp_path)
        add_and_commit("plugin", cwd=tmp_path)
        (tmp_path / "clo" / "policy.yaml").write_text(POLICY_YAML.replace("5", "9"))

        ctx = PluginContext.load(tmp_path, rev="HEAD")

        assert ctx.policy is not None and ctx.policy.stop_conditions.max_iterations == 5
        assert ctx.policy_bytes == POLICY_YAML.encode()


