from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, output_result
from clo.core.active_operation import read_active
from clo.models.caller import StatusResult


@app.command()
def status(
    project: Annotated[Path, typer.Option(help="Project directory (default: cwd)")] = Path(),
    output: OutputOption = OutputFormat.text,
) -> None:
    """Report the operation that holds the project, if any."""
    active = read_active(project.resolve())
    result = (
        StatusResult(active=False, unfinished=[])
        if active is None
        else StatusResult(
            active=True,
            kind=active.kind,
            run_id=active.run_id,
            branch=active.branch,
            at=active.at,
            pinned_revision=active.pinned_revision,
            events_file=active.events_file,
            unfinished=[],
        )
    )
    if output == OutputFormat.json:
        typer.echo(result.model_dump_json(exclude_none=True, indent=2))
    else:
        output_result(result.model_copy(), output)
