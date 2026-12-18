"""Deep module for loading and validating a CLO-managed plugin directory.

Centralizes path resolution, manifest/policy loading, and branch discovery
so that CLI commands and the run loop don't repeat this ceremony.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import yaml

from clo.core.git_ops import list_branches, list_remote_tracking_branches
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


class RunNotFoundError(PluginError):
    def __init__(self, run_id: str) -> None:
        super().__init__("RUN_NOT_FOUND", f"Run not found: {run_id}")


@dataclass(frozen=True)
class PluginPaths:
    root: Path
    manifest: Path
    policy: Path
    trace_dir: Path

    @classmethod
    def from_root(cls, root: Path) -> PluginPaths:
        clo = root / "clo"
        return cls(
            root=root,
            manifest=clo / "manifest.json",
            policy=clo / "policy.yaml",
            trace_dir=clo / "traces",
        )


@dataclass(frozen=True)
class PluginContext:
    paths: PluginPaths
    manifest: Manifest
    policy: Policy | None
    policy_bytes: bytes | None = None
    """The exact bytes ``policy`` was parsed from, read once at load time."""

    @classmethod
    def load(cls, base: Path, policy_path: Path | None = None) -> PluginContext:
        """Load and validate both manifest and policy. Raises PluginError on failure.

        ``policy_path`` names a policy file to use instead of ``clo/policy.yaml``.
        """
        paths = PluginPaths.from_root(base)
        manifest = _load_manifest(paths.manifest)
        policy, policy_bytes = _load_policy(policy_path if policy_path is not None else paths.policy)
        return cls(paths=paths, manifest=manifest, policy=policy, policy_bytes=policy_bytes)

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


def _load_policy(path: Path) -> tuple[Policy, bytes]:
    """Read ``path`` once; return the parsed policy and the bytes it was parsed from."""
    if not path.exists():
        raise PolicyNotFoundError(path)
    raw = path.read_bytes()
    try:
        return Policy.model_validate(yaml.safe_load(raw.decode())), raw
    except (yaml.YAMLError, ValueError) as e:
        raise InvalidPolicyError(path, str(e)) from e


_EXPERIMENT_PATTERN = "clo/experiments/*"


def find_experiment_branches(cwd: Path) -> list[str]:
    """Return all local clo/experiments/* branches, sorted."""
    return list_branches(_EXPERIMENT_PATTERN, cwd=cwd)


def _remote_rank(remote: str) -> tuple[int, str]:
    return (0 if remote == "origin" else 1, remote)


def _run_candidates(cwd: Path) -> dict[str, tuple[tuple[int, int, str], str]]:
    """Map each run id to its best-ranked ref: local head first, then origin, then other remotes."""
    prefix = "clo/experiments/"
    candidates: dict[str, tuple[tuple[int, int, str], str]] = {}
    for branch in find_experiment_branches(cwd):
        candidates[branch.removeprefix(prefix)] = ((0, 0, ""), branch)
    for remote, branch in list_remote_tracking_branches(_EXPERIMENT_PATTERN, cwd=cwd):
        run_id = branch.removeprefix(prefix)
        rank = (1, *_remote_rank(remote))
        if run_id not in candidates or rank < candidates[run_id][0]:
            candidates[run_id] = (rank, f"{remote}/{branch}")
    return candidates


def list_run_refs(cwd: Path) -> dict[str, str]:
    """Map each run id, in run-id order, to the ref ``resolve_run_branch`` reads for it."""
    candidates = _run_candidates(cwd)
    return {run_id: candidates[run_id][1] for run_id in sorted(candidates)}


def find_latest_experiment_branch(cwd: Path) -> str:
    """Return the ref of the most recent run branch, local or remote-tracking.

    The latest run has the greatest run id. A local head wins over a remote-tracking ref
    of the same run id; among remotes ``origin`` comes first, then alphabetical. A
    remote-tracking result is returned as ``<remote>/clo/experiments/<run-id>``, which
    ``get_experiment_log`` can read. Raises NoBranches if none found.
    """
    candidates = _run_candidates(cwd)
    if not candidates:
        raise NoBranchesError()
    return candidates[max(candidates)][1]


def resolve_run_branch(cwd: Path, run_id: str | None) -> str:
    """Return the ref of run ``run_id``, or of the latest run when ``run_id`` is None.

    Ranking matches ``find_latest_experiment_branch``. Raises RunNotFoundError for an
    unknown run id.
    """
    if run_id is None:
        return find_latest_experiment_branch(cwd)
    candidates = _run_candidates(cwd)
    if run_id not in candidates:
        raise RunNotFoundError(run_id)
    return candidates[run_id][1]
