"""Declared environment variables, validated by name and resolved per recipient.

A plugin declares names in ``manifest.secrets``; this module checks the declarations without
reading any value (:func:`check_declarations`) and then resolves one environment for each
recipient (:func:`resolve_environments`, :func:`scaffold_environment`). A value reaches only the
recipient that declared it, and a declaration of an optimizer credential is rejected, so one is
never forwarded. The adapter adds only the ordinary runtime variables.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from clo.core.plugin_context import PluginError
from clo.models.manifest import Manifest
from clo.models.policy import OptimizerConfig

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SDK_AUTH = frozenset(
    {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "AWS_BEARER_TOKEN_BEDROCK"}
)
"""Variables the optimizer's SDK conversation authenticates with, whatever the policy says."""


class SecretsError(Exception):
    pass


class DeclarationError(PluginError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("DECLARATION_CONFLICT", "; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class RecipientEnvironments:
    """The declared values each recipient receives, on top of the ordinary runtime variables."""

    runner: dict[str, str]
    evaluator: dict[str, str]


def check_declarations(manifest: Manifest, optimizer: OptimizerConfig | None = None) -> None:
    """Reject malformed or conflicting declarations; resolves no value.

    ``optimizer`` adds the policy's configured credential name to the SDK's own. Raises
    :class:`DeclarationError` naming every problem: an invalid name, a name repeated for one
    recipient (including the same name required and optional), a name declared for different
    recipients (the scaffold probe may share a runner name), or an optimizer credential.
    """
    s = manifest.secrets
    recipients = {
        "runner": [*s.required, *s.optional],
        "scaffold": s.scaffold,
        "evaluator": [*s.evaluator.required, *s.evaluator.optional],
        "standalone_run_id": [s.standalone_run_id] if s.standalone_run_id else [],
    }
    forbidden = _SDK_AUTH | ({optimizer.api_key_env} if optimizer else set())
    problems: list[str] = []
    owner_of: dict[str, str] = {}
    for recipient, names in recipients.items():
        for name in names:
            first = owner_of.setdefault(name, recipient)
            if not _NAME.match(name):
                problems.append(f"{recipient}: {name!r} is not a valid environment variable name")
            elif name in forbidden:
                problems.append(f"{recipient}: {name} is the optimizer's credential")
            elif first == recipient and names.count(name) > 1:
                problems.append(f"{recipient}: {name} is declared twice")
            elif first != recipient and {first, recipient} != {"runner", "scaffold"}:
                problems.append(f"{name} is declared for {first} and {recipient}")
    if problems:
        raise DeclarationError(sorted(set(problems)))


def policy_optimizer(path: Path) -> OptimizerConfig | None:
    """The credential name a policy file configures, read without validating the rest of it.

    Standalone evaluation has no validated policy; a file that names ``optimizer.api_key_env``
    still reserves that name. A missing or unreadable file reserves nothing.
    """
    try:
        return optimizer_in_policy(path.read_text())
    except OSError:
        return None


def optimizer_in_policy(text: str) -> OptimizerConfig | None:
    """The credential name policy ``text`` configures, or ``None`` when it names none or is unreadable."""
    try:
        section = (yaml.safe_load(text) or {}).get("optimizer")
        name = section.get("api_key_env") if isinstance(section, dict) else None
    except (yaml.YAMLError, AttributeError):
        return None
    return OptimizerConfig(api_key_env=name) if isinstance(name, str) else None


def _present(names: list[str]) -> dict[str, str]:
    return {n: os.environ[n] for n in names if n in os.environ}


def resolve_environments(manifest: Manifest, *, standalone: bool) -> RecipientEnvironments:
    """Read the declared values from the process environment, one set per launching recipient.

    The runner gets its ``required`` and ``optional`` names and, standalone only, the declared run
    ID variable; the evaluator gets its own. Raises :class:`SecretsError` when a required name of
    either is unset or empty; "0" is a value, and an unset optional name stays absent.
    """
    s = manifest.secrets
    missing = [n for n in (*s.required, *s.evaluator.required) if not os.environ.get(n)]
    if missing:
        raise SecretsError(f"Missing required secrets: {', '.join(missing)}")
    runner = _present([*s.required, *s.optional])
    if standalone and s.standalone_run_id:
        runner |= _present([s.standalone_run_id])
    return RecipientEnvironments(
        runner=runner, evaluator=_present([*s.evaluator.required, *s.evaluator.optional])
    )


def runner_environment(manifest: Manifest) -> dict[str, str]:
    """The runner's declared values alone, for an execution that starts no evaluator.

    Raises :class:`SecretsError` when a required runner name is unset or empty.
    """
    s = manifest.secrets
    missing = [n for n in s.required if not os.environ.get(n)]
    if missing:
        raise SecretsError(f"Missing required secrets: {', '.join(missing)}")
    return _present([*s.required, *s.optional])


def scaffold_environment(manifest: Manifest) -> dict[str, str]:
    """The declared values the scaffold probe receives; unset names are simply absent."""
    return _present(manifest.secrets.scaffold)
