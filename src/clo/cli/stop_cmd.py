from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, fail, output_result
from clo.core import activity
from clo.core.project_store import (
    ArtifactCopyError,
    NotAProjectError,
    ProjectRecordError,
    load_record,
    read_project,
)


@app.command()
def stop(
    project: Annotated[
        str | None, typer.Option("--project", help="Project folder (default: current directory)")
    ] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Ask the active operation to stop; the project shows it stopped once it has."""
    root = Path(project) if project else Path.cwd()
    try:
        root = root.resolve()
        load_record(root)
        running = activity.current(root)
        if running is None:
            fail("INVALID_REQUEST", "Nothing is running.")
        if not running.can_stop:
            fail("INVALID_REQUEST", f"The work on '{running.on}' cannot be stopped now.")
        activity.request_stop(root)
        result = read_project(root)
    except NotAProjectError as e:
        fail("NOT_A_PROJECT", str(e))
    except (ProjectRecordError, ArtifactCopyError, OSError) as e:
        fail("FAILED", str(e))
    output_result(result, output)
