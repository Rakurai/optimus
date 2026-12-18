"""Declared environment variables, validated by name and resolved per recipient.

A plugin declares names in ``manifest.secrets``; this module checks the declarations without
reading any value (:func:`check_declarations`) and then resolves one environment for each
recipient (:func:`resolve_environments`, :func:`scaffold_environment`). A name has one owner, so a
value reaches exactly the recipient that declared it. A declaration of an optimizer credential is
rejected, so one is never forwarded. The adapter adds only the ordinary runtime variables.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from clo.core.plugin_context import PluginError
from clo.models.manifest import Manifest
from clo.models.policy import OptimizerConfig

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_OPTIMIZER_CREDENTIALS = frozenset({"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"})
"""Names the optimizer's endpoint uses, whatever ``optimizer.api_key_env`` says."""


class SecretsError(Exception):
    pass


class DeclarationError(PluginError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("DECLARATION_CONFLICT", "; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class RecipientEnvironments:
    """The declared values each recipient receives, on top of :func:`runtime_environment`."""

    runner: dict[str, str]
    evaluator: dict[str, str]


def check_declarations(manifest: Manifest, optimizer: OptimizerConfig | None = None) -> None:
    """Reject malformed or conflicting declarations; resolves no value.

    Raises :class:`DeclarationError` naming every problem: an invalid name, a name repeated within
    a list, a name owned by more than one recipient (including the same name required and
    optional), or a name that is an optimizer credential.
    """
    secrets = manifest.secrets
    owners = {
        "required": secrets.required,
        "optional": secrets.optional,
        "evaluator": secrets.evaluator,
        "standalone_run_id": [secrets.standalone_run_id] if secrets.standalone_run_id else [],
    }
    forbidden = _OPTIMIZER_CREDENTIALS | {(optimizer or OptimizerConfig()).api_key_env}
    problems: list[str] = []
    seen: dict[str, str] = {}
    for owner, names in owners.items():
        for name in names:
            if not _NAME.match(name):
                problems.append(f"{owner}: {name!r} is not a valid environment variable name")
            elif name in forbidden:
                problems.append(f"{owner}: {name} is the optimizer's credential")
            elif name in seen:
                where = owner if seen[name] == owner else f"{seen[name]} and {owner}"
                problems.append(f"{name} is declared in {where}; a name has one owner")
            else:
                seen[name] = owner
    if problems:
        raise DeclarationError(problems)


def resolve_environments(manifest: Manifest, *, standalone: bool) -> RecipientEnvironments:
    """Read the declared values from the process environment, one set per launching recipient.

    The runner gets ``required`` and ``optional`` (and, standalone only, the declared run ID
    variable); the evaluator gets only its own. Raises :class:`SecretsError` when a required name
    is unset.
    """
    secrets = manifest.secrets
    missing = [n for n in secrets.required if n not in os.environ]
    if missing:
        raise SecretsError(f"Missing required secrets: {', '.join(missing)}")
    shared = {n: os.environ[n] for n in (*secrets.required, *secrets.optional) if n in os.environ}
    runner = dict(shared)
    run_id = secrets.standalone_run_id
    if standalone and run_id and run_id in os.environ:
        runner[run_id] = os.environ[run_id]
    evaluator = {n: os.environ[n] for n in secrets.evaluator if n in os.environ}
    return RecipientEnvironments(runner=runner, evaluator=evaluator)


def scaffold_environment(manifest: Manifest) -> dict[str, str]:
    """The declared values the scaffold probe receives; unset names are simply absent."""
    shared = (*manifest.secrets.required, *manifest.secrets.optional)
    return {n: os.environ[n] for n in shared if n in os.environ}
