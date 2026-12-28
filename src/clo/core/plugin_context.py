"""Deep module for loading and validating a CLO-managed plugin directory.

Centralizes path resolution and manifest/policy loading
so that CLI commands and the run loop don't repeat this ceremony.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import yaml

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
    def load(cls, base: Path, *, policy_path: Path | None = None) -> PluginContext:
        """Load and validate both manifest and policy. Raises PluginError on failure.

        ``policy_path`` names a policy file that wins over the plugin's own.
        """
        paths = PluginPaths.from_root(base)
        manifest = _load_manifest(paths.manifest)
        policy, policy_bytes = _load_policy(policy_path or paths.policy)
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
    """Read ``path`` once; return the parsed policy and the bytes it came from."""
    if not path.exists():
        raise PolicyNotFoundError(path)
    raw = path.read_bytes()
    try:
        return Policy.model_validate(yaml.safe_load(raw.decode())), raw
    except (yaml.YAMLError, ValueError) as e:
        raise InvalidPolicyError(path, str(e)) from e
