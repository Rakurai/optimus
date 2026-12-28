"""Find installed plugins by entry point, load them and read their description."""

from __future__ import annotations

from importlib.metadata import entry_points

from clo.models.plugin import DomainDescription, DomainPlugin

PLUGIN_GROUP = "clo.plugins"


class UnknownPluginError(Exception):
    """No installed distribution registers the plugin id."""

    def __init__(self, name: str) -> None:
        super().__init__(f"No plugin '{name}' is installed in entry-point group '{PLUGIN_GROUP}'.")
        self.name = name


class PluginLoadError(Exception):
    """An installed plugin could not be imported, constructed or described."""

    def __init__(self, name: str, cause: BaseException) -> None:
        super().__init__(f"Plugin '{name}' failed to load: {type(cause).__name__}: {cause}")
        self.name = name


def installed_plugins() -> list[str]:
    """The IDs of the installed plugins, sorted; none is imported."""
    return sorted({e.name for e in entry_points(group=PLUGIN_GROUP)})


def load_plugin(name: str) -> DomainPlugin:
    """Import and construct the named plugin.

    Raises :class:`UnknownPluginError` when none is installed under ``name`` and
    :class:`PluginLoadError`, carrying the cause, when its entry point fails to import or its
    constructor raises.
    """
    ep = next((e for e in entry_points(group=PLUGIN_GROUP) if e.name == name), None)
    if ep is None:
        raise UnknownPluginError(name)
    try:
        plugin: DomainPlugin = ep.load()()
    except Exception as exc:
        raise PluginLoadError(name, exc) from exc
    return plugin


def describe_plugin(name: str) -> DomainDescription:
    """Instantiate the named plugin and call `describe()` only.

    Raises :class:`UnknownPluginError` when none is installed under ``name`` and
    :class:`PluginLoadError`, carrying the cause, when its entry point fails to import, its
    constructor raises, or ``describe()`` does not return a valid description.
    """
    plugin = load_plugin(name)
    try:
        return DomainDescription.model_validate(plugin.describe())
    except Exception as exc:
        raise PluginLoadError(name, exc) from exc
