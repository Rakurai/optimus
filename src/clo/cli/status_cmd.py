from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, fail, output_result
from clo.core.project_store import (
    ArtifactCopyError,
    NotAProjectError,
    ProjectRecordError,
    read_project,
)


@app.command()
def status(
    project: Annotated[
        str | None, typer.Option("--project", help="Project folder (default: current directory)")
    ] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show the project: its plugin, watch path and branches."""
    try:
        result = read_project(Path(project) if project else Path.cwd())
    except NotAProjectError as e:
        fail("NOT_A_PROJECT", str(e))
    except (ProjectRecordError, ArtifactCopyError) as e:
        fail("FAILED", str(e))
    output_result(result, output)
