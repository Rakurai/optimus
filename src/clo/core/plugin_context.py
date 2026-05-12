"""Deep module for loading and validating a CLO-managed plugin directory.

Centralizes path resolution, manifest/policy loading, and branch discovery
so that CLI commands and the run loop don't repeat this ceremony.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import yaml

from clo.core.git_ops import GitError, run_git
from clo.models.manifest import Manifest
from clo.models.policy import Policy


class PluginError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ManifestNotFoundError(PluginError):
    def __init__(self, path: Path) -> None:
        super().__init__("MANIFEST_NOT_FOUND", f"Manifest not found: {path}")


class PolicyNotFoundError(PluginError):
    def __init__(self, path: Path) -> None:
        super().__init__("POLICY_NOT_FOUND", f"Policy not found: {path}")


class InvalidManifestError(PluginError):
    def __init__(self, path: Path, reason: str) -> None:
        super().__init__("MANIFEST_INVALID", f"Invalid manifest at {path}: {reason}")


class InvalidPolicyError(PluginError):
    def __init__(self, path: Path, reason: str) -> None:
        super().__init__("POLICY_INVALID", f"Invalid policy at {path}: {reason}")


class NoBranchesError(PluginError):
    def __init__(self) -> None:
        super().__init__("NO_EXPERIMENTS", "No experiment branches found.")


@dataclass(frozen=True)
class PluginPaths:
    root: Path
    manifest: Path
    policy: Path
    trace_dir: Path
    memory_dir: Path

    @classmethod
    def from_root(cls, root: Path) -> PluginPaths:
        clo = root / "clo"
        return cls(
            root=root,
            manifest=clo / "manifest.json",
            policy=clo / "policy.yaml",
            trace_dir=clo / "traces",
            memory_dir=clo / "memory",
        )


@dataclass(frozen=True)
class PluginContext:
    paths: PluginPaths
    manifest: Manifest
    policy: Policy | None

    @classmethod
    def load(cls, base: Path) -> PluginContext:
        """Load and validate both manifest and policy. Raises PluginError on failure."""
        paths = PluginPaths.from_root(base)
        manifest = _load_manifest(paths.manifest)
        policy = _load_policy(paths.policy)
        return cls(paths=paths, manifest=manifest, policy=policy)

    @classmethod
    def load_manifest_only(cls, base: Path) -> PluginContext:
        """Load manifest only. Policy is None. For commands that don't need policy."""
        paths = PluginPaths.from_root(base)
        manifest = _load_manifest(paths.manifest)
        return cls(paths=paths, manifest=manifest, policy=None)


def _load_manifest(path: Path) -> Manifest:
    if not path.exists():
        raise ManifestNotFoundError(path)
    try:
        return Manifest.model_validate_json(path.read_text())
    except (json.JSONDecodeError, ValueError) as e:
        raise InvalidManifestError(path, str(e)) from e


def _load_policy(path: Path) -> Policy:
    if not path.exists():
        raise PolicyNotFoundError(path)
    try:
        return Policy.model_validate(yaml.safe_load(path.read_text()))
    except (yaml.YAMLError, ValueError) as e:
        raise InvalidPolicyError(path, str(e)) from e


def find_experiment_branches(cwd: Path) -> list[str]:
    """Return all clo/experiments/* branches, sorted."""
    try:
        output = run_git("branch", "--list", "clo/experiments/*", cwd=cwd)
    except GitError:
        return []
    branches = [b.strip().lstrip("* ") for b in output.splitlines() if b.strip()]
    return sorted(branches)


def find_latest_experiment_branch(cwd: Path) -> str:
    """Return the most recent experiment branch. Raises NoBranches if none found."""
    branches = find_experiment_branches(cwd)
    if not branches:
        raise NoBranchesError()
    return branches[-1]
