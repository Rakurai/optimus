from __future__ import annotations

import json
import sys
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, NoReturn

import typer

if TYPE_CHECKING:
    from clo.core.operation_error import OperationError
    from clo.models.caller import OperationName

app = typer.Typer(name="clo", no_args_is_help=True)


class OutputFormat(StrEnum):
    text = "text"
    json = "json"


OutputOption = Annotated[
    OutputFormat,
    typer.Option("--output", "-o", help="Output format"),
]

PluginDirOption = Annotated[
    str,
    typer.Option("--plugin-dir", "-d", help="Plugin directory (default: cwd)"),
]


def get_plugin_dir(plugin_dir: str | None) -> str:
    import os

    return os.path.abspath(plugin_dir or os.getcwd())


def output_result(data: object, fmt: OutputFormat) -> None:
    from pydantic import BaseModel

    if fmt == OutputFormat.json:
        if isinstance(data, BaseModel):
            sys.stdout.write(data.model_dump_json(indent=2) + "\n")
        else:
            sys.stdout.write(json.dumps(data, indent=2, default=str) + "\n")
    elif isinstance(data, BaseModel):
        for key, value in data.model_dump().items():
            sys.stdout.write(f"{key}: {value}\n")
    else:
        sys.stdout.write(str(data) + "\n")


def exit_with_error(
    error: OperationError,
    operation: OperationName,
    fmt: OutputFormat,
    run_id: str | None = None,
) -> NoReturn:
    """End a caller-contract command with its error document and the category's exit code."""
    from clo.models.caller import (
        ErrorDocument,
        category_for,
        disposition_for,
        exit_code_for,
    )

    category = category_for(error.code)
    if fmt == OutputFormat.json:
        document = ErrorDocument(
            operation=operation,
            run_id=error.run_id or run_id,
            pinned_revision=error.pinned_revision,
            disposition=disposition_for(category),
            code=error.code,
            category=category,
            stage=error.stage,
            message=error.message,
            guidance=error.guidance,
            details=error.details,
        )
        typer.echo(document.model_dump_json(exclude_none=True), err=True)
    else:
        typer.echo(f"Error: {error.message}", err=True)
    raise typer.Exit(exit_code_for(category))


def output_error(
    code: str, message: str, fmt: OutputFormat, details: dict[str, object] | None = None
) -> None:
    from clo.models.cli import CLIError

    if fmt == OutputFormat.json:
        err = CLIError(code=code, message=message, details=details)
        typer.echo(err.model_dump_json(), err=True)
    else:
        typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(1)
