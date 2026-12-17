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


def _refuse_incompatible_hooks(adapter: PlatformAdapter) -> None:
    """Reject, before any work, a hook shaped for the retired role-based contract."""
    name = type(adapter).__name__
    fragment = getattr(adapter, "prompt_fragment", None)
    if callable(fragment):
        required = [
            p
            for p in inspect.signature(fragment).parameters.values()
            if p.default is p.empty and p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
        ]
        if required:
            raise AdapterLoadError(
                f"Adapter '{name}' is incompatible: prompt_fragment must be callable as "
                "prompt_fragment(self) with no role argument. Remove the extra parameter."
            )
    if hasattr(adapter, "proposer_precheck"):
        raise AdapterLoadError(
            f"Adapter '{name}' is incompatible: it defines the retired proposer_precheck hook, "
            "which is never called. Move its logic into check(self, diff, context) and "
            "remove proposer_precheck."
        )


def _validate_schema(schema: type[BaseModel] | None, data: object | None, label: str) -> None:
    if schema is None or data is None:
        return
    try:
        schema.model_validate(data)
    except PydanticValidationError as e:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in err['loc'])}: {err['msg']}" for err in e.errors()
        )
        raise AdapterLoadError(f"Invalid {label}: {problems}") from None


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
