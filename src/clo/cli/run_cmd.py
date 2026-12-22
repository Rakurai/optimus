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


def _refuse_request(code: str, correction: str, path: str = "request") -> OperationError:
    return OperationError(
        "INVALID_REQUEST",
        "input",
        "The request document cannot be used.",
        "Correct the request document and run again.",
        {"errors": [{"path": path, "code": code, "correction": correction}]},
    )


def _read_request(source: str | None) -> dict[str, JsonValue]:
    """The request document: empty when absent, stdin for ``-``; refused when unusable."""
    if source is None:
        return {}
    try:
        text = sys.stdin.read() if source == "-" else Path(source).read_text()
    except (OSError, UnicodeDecodeError) as error:
        raise _refuse_request(
            "FIELD_VALUE", f"Give a readable request file or - for stdin ({type(error).__name__})."
        ) from error
    if not text.strip():
        return {}
    try:
        document = json.loads(text)
    except ValueError as error:
        raise _refuse_request("FIELD_VALUE", "Give the request as valid JSON.") from error
    if not isinstance(document, dict):
        raise _refuse_request("FIELD_TYPE", "Give the request as a JSON object.")
    return document


def _merge_flags(
    request: dict[str, JsonValue], flags: dict[str, JsonValue | None]
) -> dict[str, JsonValue]:
    """The request with each given flag as its key; a key given both ways is refused."""
    merged = dict(request)
    for key, value in flags.items():
        if value is None:
            continue
        if key in merged:
            raise _refuse_request(
                "FIELD_VALUE", f"Give {key} by the flag or in the request, not both.", key
            )
        merged[key] = value
    return merged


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
    output: OutputOption = OutputFormat.text,
) -> None:
    """Execute the project's plugin once and observe the outputs."""
    try:
        flags: dict[str, JsonValue | None] = {
            "at": at,
            "count": _count_value(count),
            "combine": list(combine) if combine else None,
        }
        document = _merge_flags(_read_request(request), flags)
        result = run_on_current_tree(project.resolve(), document)
    except OperationError as error:
        exit_with_error(error, "run", output)
    if output == OutputFormat.json:
        typer.echo(result.model_dump_json(exclude_none=True, indent=2))
    else:
        output_result(result.model_copy(), output)
