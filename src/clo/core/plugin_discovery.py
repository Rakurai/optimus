"""Find installed plugins by entry point and read their description."""

from __future__ import annotations

from importlib.metadata import entry_points

from clo.models.plugin import DomainDescription

PLUGIN_GROUP = "clo.plugins"


class UnknownPluginError(Exception):
    """No installed distribution registers the plugin id."""

    def __init__(self, name: str) -> None:
        super().__init__(f"No plugin '{name}' is installed in entry-point group '{PLUGIN_GROUP}'.")
        self.name = name


def describe_plugin(name: str) -> DomainDescription:
    """Instantiate the named plugin and call `describe()` only."""
    ep = next((e for e in entry_points(group=PLUGIN_GROUP) if e.name == name), None)
    if ep is None:
        raise UnknownPluginError(name)
    plugin = ep.load()()
    return DomainDescription.model_validate(plugin.describe())
