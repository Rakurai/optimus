from __future__ import annotations

import json
from pathlib import Path

import pytest

from clo.core.plugin_context import (
    InvalidManifestError,
    InvalidPolicyError,
    ManifestNotFoundError,
    NoBranchesError,
    PluginContext,
    PluginPaths,
    PolicyNotFoundError,
    find_experiment_branches,
    find_latest_experiment_branch,
)
import git

from tests.git_helpers import add_and_commit, init_repo


MANIFEST_DATA = {
    "id": "test-plugin",
    "name": "Test Plugin",
    "runtime": {"type": "cli", "entrypoint": "python plugin/run.py"},
    "evaluation": {"evaluator": "clo/evaluator.py"},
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


class TestBranchDiscovery:
    def test_no_branches(self, tmp_path: Path) -> None:
        init_repo(tmp_path)
        (tmp_path / "f.txt").write_text("x")
        add_and_commit("init", cwd=tmp_path)

        assert find_experiment_branches(tmp_path) == []

    def test_find_branches(self, tmp_path: Path) -> None:
        init_repo(tmp_path)
        (tmp_path / "f.txt").write_text("x")
        add_and_commit("init", cwd=tmp_path)

        repo = git.Repo(tmp_path)
        repo.create_head("clo/experiments/run-aaa")
        repo.create_head("clo/experiments/run-zzz")

        branches = find_experiment_branches(tmp_path)
        assert len(branches) == 2
        assert branches[0] == "clo/experiments/run-aaa"
        assert branches[1] == "clo/experiments/run-zzz"

    def test_find_latest(self, tmp_path: Path) -> None:
        init_repo(tmp_path)
        (tmp_path / "f.txt").write_text("x")
        add_and_commit("init", cwd=tmp_path)

        repo = git.Repo(tmp_path)
        repo.create_head("clo/experiments/run-001")
        repo.create_head("clo/experiments/run-002")

        assert find_latest_experiment_branch(tmp_path) == "clo/experiments/run-002"

    def test_find_latest_no_branches(self, tmp_path: Path) -> None:
        init_repo(tmp_path)
        (tmp_path / "f.txt").write_text("x")
        add_and_commit("init", cwd=tmp_path)

        with pytest.raises(NoBranchesError):
            find_latest_experiment_branch(tmp_path)


def _repo_with_remotes(tmp_path: Path, remotes: list[str]) -> git.Repo:
    init_repo(tmp_path)
    (tmp_path / "f.txt").write_text("x")
    add_and_commit("init", cwd=tmp_path)
    repo = git.Repo(tmp_path)
    for name in remotes:
        repo.create_remote(name, f"https://example.invalid/{name}.git")
    return repo


def _track(repo: git.Repo, remote: str, run_id: str) -> None:
    repo.git.update_ref(f"refs/remotes/{remote}/clo/experiments/{run_id}", "HEAD")


class TestRemoteTrackingDiscovery:
    def test_remote_only_run_is_found(self, tmp_path: Path) -> None:
        repo = _repo_with_remotes(tmp_path, ["origin"])
        _track(repo, "origin", "run-001")

        assert find_latest_experiment_branch(tmp_path) == "origin/clo/experiments/run-001"

    def test_greatest_run_id_wins_across_local_and_remote(self, tmp_path: Path) -> None:
        repo = _repo_with_remotes(tmp_path, ["origin"])
        repo.create_head("clo/experiments/run-001")
        _track(repo, "origin", "run-002")

        assert find_latest_experiment_branch(tmp_path) == "origin/clo/experiments/run-002"

    def test_local_head_beats_remote_of_same_run_id(self, tmp_path: Path) -> None:
        repo = _repo_with_remotes(tmp_path, ["origin"])
        repo.create_head("clo/experiments/run-001")
        _track(repo, "origin", "run-001")

        assert find_latest_experiment_branch(tmp_path) == "clo/experiments/run-001"

    def test_origin_beats_other_remotes_for_same_run_id(self, tmp_path: Path) -> None:
        repo = _repo_with_remotes(tmp_path, ["alpha", "origin"])
        _track(repo, "alpha", "run-001")
        _track(repo, "origin", "run-001")

        assert find_latest_experiment_branch(tmp_path) == "origin/clo/experiments/run-001"

    def test_other_remotes_are_alphabetical(self, tmp_path: Path) -> None:
        repo = _repo_with_remotes(tmp_path, ["zeta", "beta"])
        _track(repo, "zeta", "run-001")
        _track(repo, "beta", "run-001")

        assert find_latest_experiment_branch(tmp_path) == "beta/clo/experiments/run-001"

    def test_unrelated_remote_branches_are_ignored(self, tmp_path: Path) -> None:
        repo = _repo_with_remotes(tmp_path, ["origin"])
        repo.git.update_ref("refs/remotes/origin/main", "HEAD")

        with pytest.raises(NoBranchesError):
            find_latest_experiment_branch(tmp_path)
