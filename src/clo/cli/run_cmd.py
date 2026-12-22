from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer
from pydantic import JsonValue

from clo.cli.app import OutputFormat, OutputOption, app, exit_with_error, output_result
from clo.cli.request_document import merge_flags, read_request
from clo.core.operation_error import OperationError
from clo.core.plugin_run import run_on_current_tree


def _count_value(text: str | None) -> JsonValue | None:
    """The flag as the request's integer, or its text so validation refuses it as FIELD_TYPE."""
    if text is None:
        return None
    try:
        return int(text)
    except ValueError:
        return text


@app.command()
def run(
    project: Annotated[Path, typer.Option(help="Project directory (default: cwd)")] = Path(),
    request: Annotated[
        str | None, typer.Option(help="Request document path, or - for stdin")
    ] = None,
    at: Annotated[
        str | None, typer.Option(help="Run this recorded revision instead of the current tree")
    ] = None,
    count: Annotated[str | None, typer.Option(help="Number of samples to request")] = None,
    combine: Annotated[
        list[str] | None,
        typer.Option(help="Batch id to include in the combined view; repeat for more"),
    ] = None,
    events: Annotated[
        Path | None, typer.Option(help="Append the run's event lines to this file")
    ] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Execute the project's plugin once and observe the outputs."""
    try:
        flags: dict[str, JsonValue | None] = {
            "at": at,
            "count": _count_value(count),
            "combine": list(combine) if combine else None,
        }
        document = merge_flags(read_request(request), flags)
        result = run_on_current_tree(project.resolve(), document, events)
    except OperationError as error:
        exit_with_error(error, "run", output)
    if output == OutputFormat.json:
        typer.echo(result.model_dump_json(exclude_none=True, indent=2))
    else:
        output_result(result.model_copy(), output)
