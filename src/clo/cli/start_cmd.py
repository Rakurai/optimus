from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, fail, load_request, output_result
from clo.core.plugin_discovery import PluginLoadError, UnknownPluginError, describe_plugin
from clo.core.project_store import (
    DestinationError,
    DestinationNotEmptyError,
    InitialArtifactError,
    create_project,
    read_project,
)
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
    try:
        description = describe_plugin(req.plugin)
    except (UnknownPluginError, PluginLoadError) as e:
        fail("INVALID_REQUEST", str(e), {"plugin": str(e)})
    folder = Path(req.folder)
    try:
        create_project(
            folder,
            req.name,
            description,
            Path(req.initial_artifact) if req.initial_artifact is not None else None,
        )
    except (DestinationNotEmptyError, DestinationError, InitialArtifactError) as e:
        fail("INVALID_REQUEST", str(e), {e.field: str(e)})
    output_result(read_project(folder), output)
