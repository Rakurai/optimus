from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.core.plugin_context import (
    InvalidManifestError,
    InvalidPolicyError,
    ManifestNotFoundError,
    PluginContext,
    PluginPaths,
    PolicyNotFoundError,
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


class TestPluginPaths:
    def test_from_root(self, tmp_path: Path) -> None:
        paths = PluginPaths.from_root(tmp_path)
        assert paths.root == tmp_path
        assert paths.manifest == tmp_path / "clo" / "manifest.json"
        assert paths.policy == tmp_path / "clo" / "policy.yaml"
        assert paths.trace_dir == tmp_path / "clo" / "traces"


class TestPluginContextLoad:
    def test_load_valid(self, tmp_path: Path) -> None:
        _setup_plugin(tmp_path)
        ctx = PluginContext.load(tmp_path)
        assert ctx.manifest.id == "test-plugin"
        assert ctx.policy is not None
        assert ctx.policy.objective.primary_metric == "field_f1"

    def test_load_missing_manifest(self, tmp_path: Path) -> None:
        _setup_plugin(tmp_path, manifest=False)
        with pytest.raises(ManifestNotFoundError):
            PluginContext.load(tmp_path)

    def test_load_missing_policy(self, tmp_path: Path) -> None:
        _setup_plugin(tmp_path, policy=False)
        with pytest.raises(PolicyNotFoundError):
            PluginContext.load(tmp_path)

    def test_load_invalid_manifest(self, tmp_path: Path) -> None:
        _setup_plugin(tmp_path)
        (tmp_path / "clo" / "manifest.json").write_text("not json")
        with pytest.raises(InvalidManifestError):
            PluginContext.load(tmp_path)

    def test_load_invalid_policy(self, tmp_path: Path) -> None:
        _setup_plugin(tmp_path)
        (tmp_path / "clo" / "policy.yaml").write_text("objective: [bad]")
        with pytest.raises(InvalidPolicyError):
            PluginContext.load(tmp_path)


class TestPluginContextLoadManifestOnly:
    def test_load_manifest_only(self, tmp_path: Path) -> None:
        _setup_plugin(tmp_path, policy=False)
        ctx = PluginContext.load_manifest_only(tmp_path)
        assert ctx.manifest.id == "test-plugin"
        assert ctx.policy is None

    def test_load_manifest_only_missing(self, tmp_path: Path) -> None:
        with pytest.raises(ManifestNotFoundError):
            PluginContext.load_manifest_only(tmp_path)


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

    def test_a_policy_path_wins_over_the_revision(self, tmp_path: Path) -> None:
        init_repo(tmp_path)
        _setup_plugin(tmp_path)
        add_and_commit("plugin", cwd=tmp_path)
        supplied = tmp_path / "supplied.yaml"
        supplied.write_text(POLICY_YAML.replace("5", "7"))

        ctx = PluginContext.load(tmp_path, rev="HEAD", policy_path=supplied)

        assert ctx.policy is not None and ctx.policy.stop_conditions.max_iterations == 7

    def test_a_revision_without_the_manifest_is_refused(self, tmp_path: Path) -> None:
        init_repo(tmp_path)
        (tmp_path / "f.txt").write_text("x")
        add_and_commit("init", cwd=tmp_path)
        _setup_plugin(tmp_path)

        with pytest.raises(ManifestNotFoundError):
            PluginContext.load(tmp_path, rev="HEAD")
