from __future__ import annotations

import json
import sys
from enum import StrEnum
from typing import Annotated

import typer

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
