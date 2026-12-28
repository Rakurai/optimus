from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, fail, load_request, output_result
from clo.core.plugin_discovery import PluginLoadError, UnknownPluginError, describe_plugin
from clo.core.project_store import DestinationNotEmptyError, create_project, read_project
from clo.models.caller import StartRequest


@app.command()
def start(
    request: Annotated[
        str, typer.Option("--request", help="Path to a StartRequest JSON file, or - for stdin")
    ],
    output: OutputOption = OutputFormat.text,
) -> None:
    """Start a project in an empty folder through an installed plugin."""
    req = load_request(request, StartRequest)
    if req.initial_artifact is not None:
        fail(
            "INVALID_REQUEST",
            "An initial artifact cannot be supplied yet.",
            {"initial_artifact": "Not supported yet."},
        )
    try:
        description = describe_plugin(req.plugin)
    except (UnknownPluginError, PluginLoadError) as e:
        fail("INVALID_REQUEST", str(e), {"plugin": str(e)})
    folder = Path(req.folder)
    try:
        create_project(folder, req.name, description)
    except DestinationNotEmptyError as e:
        fail("INVALID_REQUEST", str(e), {e.field: str(e)})
    output_result(read_project(folder), output)
