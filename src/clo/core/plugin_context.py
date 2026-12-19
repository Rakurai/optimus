"""Deep module for loading and validating a CLO-managed plugin directory.

Centralizes path resolution and manifest/policy loading
so that CLI commands and the run loop don't repeat this ceremony.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import yaml

from clo.core.git_ops import read_blob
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
    def load(
        cls, base: Path, *, rev: str | None = None, policy_path: Path | None = None
    ) -> PluginContext:
        """Load and validate both manifest and policy. Raises PluginError on failure.

        With ``rev`` the manifest and policy are read from that revision instead of the working
        tree. ``policy_path`` names a policy file that wins over both.
        """
        paths = PluginPaths.from_root(base)
        manifest_blob = _blob(base, rev, "clo/manifest.json")
        if rev is not None and manifest_blob is None:
            raise ManifestNotFoundError(Path(f"{rev}:clo/manifest.json"))
        manifest = _load_manifest(paths.manifest, manifest_blob)
        if policy_path is not None:
            policy, policy_bytes = _load_policy(policy_path)
        else:
            policy_blob = _blob(base, rev, "clo/policy.yaml")
            if rev is not None and policy_blob is None:
                raise PolicyNotFoundError(Path(f"{rev}:clo/policy.yaml"))
            policy, policy_bytes = _load_policy(paths.policy, policy_blob)
        return cls(paths=paths, manifest=manifest, policy=policy, policy_bytes=policy_bytes)

    @classmethod
    def load_manifest_only(cls, base: Path) -> PluginContext:
        """Load manifest only. Policy is None. For commands that don't need policy."""
        paths = PluginPaths.from_root(base)
        manifest = _load_manifest(paths.manifest)
        return cls(paths=paths, manifest=manifest, policy=None)


def _blob(base: Path, rev: str | None, path: str) -> bytes | None:
    """The file at ``rev``, or ``None`` when no revision is given or it lacks the file."""
    return None if rev is None else read_blob(rev, path, cwd=base)


def _load_manifest(path: Path, blob: bytes | None = None) -> Manifest:
    if blob is None and not path.exists():
        raise ManifestNotFoundError(path)
    try:
        return Manifest.model_validate_json(path.read_text() if blob is None else blob)
    except (json.JSONDecodeError, ValueError) as e:
        raise InvalidManifestError(path, str(e)) from e


def _load_policy(path: Path, blob: bytes | None = None) -> tuple[Policy, bytes]:
    """Read ``path`` (or ``blob``) once; return the parsed policy and the bytes it came from."""
    if blob is None and not path.exists():
        raise PolicyNotFoundError(path)
    raw = path.read_bytes() if blob is None else blob
    try:
        return Policy.model_validate(yaml.safe_load(raw.decode())), raw
    except (yaml.YAMLError, ValueError) as e:
        raise InvalidPolicyError(path, str(e)) from e
