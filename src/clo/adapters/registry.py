from __future__ import annotations

import importlib
import inspect
from importlib.metadata import entry_points

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError

from clo.adapters.base import PlatformAdapter
from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.manifest import Manifest
from clo.models.policy import Policy


class AdapterLoadError(Exception):
    pass


def _load_explicit(import_path: str) -> PlatformAdapter:
    """Load adapter from 'pkg.mod:ClassName' import path."""
    if ":" not in import_path:
        raise AdapterLoadError(f"Invalid explicit import path (missing ':'): {import_path}")
    module_path, class_name = import_path.rsplit(":", 1)
    try:
        module = importlib.import_module(module_path)
    except ImportError as e:
        raise AdapterLoadError(f"Cannot import module '{module_path}': {e}") from e
    cls = getattr(module, class_name, None)
    if cls is None:
        raise AdapterLoadError(f"Class '{class_name}' not found in '{module_path}'")
    return cls()  # type: ignore[no-any-return]


def _load_entry_point(name: str) -> PlatformAdapter:
    """Load adapter by entry-point name under the 'clo.platforms' group."""
    eps = entry_points(group="clo.platforms")
    ep = next((e for e in eps if e.name == name), None)
    if ep is None:
        raise AdapterLoadError(
            f"No entry point '{name}' found in group 'clo.platforms'. "
            "Register it in pyproject.toml under [project.entry-points.'clo.platforms']."
        )
    cls = ep.load()
    return cls()  # type: ignore[no-any-return]


def _callable_with(adapter: PlatformAdapter, hook: str, *args: object) -> bool:
    """Whether ``adapter.<hook>`` accepts ``args`` as positional arguments, as the platform calls it.

    The hook is never called: its signature is bound to placeholder arguments. A hook whose
    signature cannot be read is given the benefit of the doubt.
    """
    candidate = getattr(adapter, hook, None)
    if not callable(candidate):
        return False
    try:
        signature = inspect.signature(candidate)
    except (TypeError, ValueError):
        return True
    try:
        signature.bind(*args)
    except TypeError:
        return False
    return True


def _refuse_incompatible_hooks(adapter: PlatformAdapter) -> None:
    """Reject, before any work, a hook the platform could not call as published."""
    name = type(adapter).__name__
    if hasattr(adapter, "prompt_fragment") and not _callable_with(adapter, "prompt_fragment"):
        raise AdapterLoadError(
            f"Adapter '{name}' is incompatible: prompt_fragment must be a method callable as "
            "prompt_fragment(self) with no other required argument, such as a role."
        )
    if hasattr(adapter, "check") and not _callable_with(adapter, "check", "", None):
        raise AdapterLoadError(
            f"Adapter '{name}' is incompatible: check must be a method callable as "
            "check(self, diff, context) with no other required argument."
        )
    if hasattr(adapter, "proposer_precheck"):
        raise AdapterLoadError(
            f"Adapter '{name}' is incompatible: it defines the retired proposer_precheck hook, "
            "which is never called. Move its logic into check(self, diff, context) and "
            "remove proposer_precheck."
        )


def _validate_schema(schema: type[BaseModel] | None, data: object | None, label: str) -> None:
    """Validate ``data`` against ``schema``, naming only fields the schema itself declares.

    Pydantic's messages and locations can carry the rejected value, through a custom validator's
    text or a user-supplied key, so neither is relayed.
    """
    if schema is None or data is None:
        return
    try:
        schema.model_validate(data)
    except PydanticValidationError as e:
        declared = {name: name for name in schema.model_fields}
        declared |= {str(f.alias): n for n, f in schema.model_fields.items() if f.alias}
        fields: set[str] = set()
        unnamed = False
        for err in e.errors(include_input=False, include_url=False):
            loc = err["loc"]
            if loc and isinstance(loc[0], str) and loc[0] in declared:
                fields.add(declared[loc[0]])
            else:
                unnamed = True
        problems = [f"invalid value for field '{field}'" for field in sorted(fields)]
        if unnamed:
            problems.append("other entries do not match the schema")
        raise AdapterLoadError(f"Invalid {label}: {'; '.join(problems)}") from None


def load_adapter(manifest: Manifest, policy: Policy | None = None) -> PlatformAdapter:
    """Resolve and return the appropriate PlatformAdapter for the given manifest.

    Discovery order:
    1. ``manifest.platform`` containing ``:`` → explicit ``pkg.mod:Class`` import path
    2. ``manifest.platform`` without ``:`` → entry-point lookup in the
       ``clo.platforms`` group
    3. Unset / ``None`` → :class:`CLISubprocessAdapter` (the framework's
       built-in two-script plugin contract)

    Validates ``platform_config`` and ``platform_policy`` against the
    adapter's declared schemas.
    """
    platform = manifest.platform

    if not platform:
        adapter: PlatformAdapter = CLISubprocessAdapter()
    elif ":" in platform:
        adapter = _load_explicit(platform)
    else:
        adapter = _load_entry_point(platform)

    _refuse_incompatible_hooks(adapter)
    _validate_schema(
        adapter.platform_config_schema,
        manifest.platform_config,
        "manifest.platform_config",
    )
    if policy is not None:
        _validate_schema(
            adapter.platform_policy_schema,
            policy.platform_policy,
            "policy.platform_policy",
        )

    return adapter
