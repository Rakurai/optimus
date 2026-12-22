from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Annotated

import typer
from pydantic import JsonValue

from clo.cli.app import OutputFormat, OutputOption, app, exit_with_error, output_result
from clo.core.operation_error import OperationError
from clo.core.plugin_run import run_on_current_tree


def _read_request(source: str | None) -> dict[str, JsonValue]:
    """The request document: empty when absent, stdin for ``-``."""
    if source is None:
        return {}
    text = sys.stdin.read() if source == "-" else Path(source).read_text()
    if not text.strip():
        return {}
    document = json.loads(text)
    return document if isinstance(document, dict) else {}


@app.command()
def run(
    project: Annotated[Path, typer.Option(help="Project directory (default: cwd)")] = Path(),
    request: Annotated[
        str | None, typer.Option(help="Request document path, or - for stdin")
    ] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Execute the project's plugin once on the current tree and observe the outputs."""
    try:
        result = run_on_current_tree(project.resolve(), _read_request(request))
    except OperationError as error:
        exit_with_error(error, "run", output)
    if output == OutputFormat.json:
        typer.echo(result.model_dump_json(exclude_none=True, indent=2))
    else:
        output_result(result.model_copy(), output)
