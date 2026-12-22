"""Loading the plugin a project's manifest names (O4)."""

from __future__ import annotations

import importlib

from clo.core.operation_error import OperationError
from clo.models.manifest import Manifest
from clo.models.plugin import DomainPlugin


def load_plugin(manifest: Manifest) -> DomainPlugin:
    """Import ``manifest.plugin`` (``package.module:ClassName``) and construct it with no arguments."""
    name = manifest.plugin
    if name is None or not name.strip():
        raise _unavailable("The project's manifest does not name a plugin.", None)
    module_name, separator, class_name = name.strip().partition(":")
    if not separator or not module_name or not class_name:
        raise _unavailable("The manifest's plugin is not spelled package.module:ClassName.", name)

    try:
        cls = getattr(importlib.import_module(module_name), class_name)
    except (ImportError, AttributeError) as exc:
        raise _unavailable(
            f"The plugin {name} could not be imported ({type(exc).__name__}).", name
        ) from exc
    if not isinstance(cls, type):
        raise _unavailable(f"The plugin {name} is not a class.", name)

    try:
        plugin = cls()
    except Exception as exc:
        raise _unavailable(
            f"The plugin {name} could not be constructed ({type(exc).__name__}).", name
        ) from exc
    if not isinstance(plugin, DomainPlugin):
        raise _unavailable(f"The plugin {name} does not implement DomainPlugin.", name)
    return plugin


def _unavailable(message: str, name: str | None) -> OperationError:
    return OperationError(
        "PLUGIN_UNAVAILABLE",
        "project_state",
        message,
        "Set the manifest's plugin to an importable package.module:ClassName "
        "that implements DomainPlugin.",
        None if name is None else {"plugin": name},
    )
