from __future__ import annotations

import os
import re

from clo.models.manifest import Manifest


class SecretsError(Exception):
    pass


def load_secrets(manifest: Manifest) -> dict[str, str]:
    secrets: dict[str, str] = {}
    missing: list[str] = []

    for name in manifest.secrets.required:
        val = os.environ.get(name)
        if val is None:
            missing.append(name)
        else:
            secrets[name] = val

    if missing:
        raise SecretsError(f"Missing required secrets: {', '.join(missing)}")

    for name in manifest.secrets.optional:
        val = os.environ.get(name)
        if val is not None:
            secrets[name] = val

    return secrets


def scope_secrets_for_plugin(secrets: dict[str, str], manifest: Manifest) -> dict[str, str]:
    declared = set(manifest.secrets.required) | set(manifest.secrets.optional)
    return {k: v for k, v in secrets.items() if k in declared}


def redact(text: str, secrets: dict[str, str]) -> str:
    result = text
    for value in secrets.values():
        if value:
            result = result.replace(value, "[REDACTED]")
    return result
