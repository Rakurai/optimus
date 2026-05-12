from __future__ import annotations

import json
import sys
from enum import Enum
from typing import Annotated

import typer

app = typer.Typer(name="clo", no_args_is_help=True)


class OutputFormat(str, Enum):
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

    return plugin_dir or os.getcwd()


def output_result(data: object, fmt: OutputFormat) -> None:
    from pydantic import BaseModel

    if fmt == OutputFormat.json:
        if isinstance(data, BaseModel):
            sys.stdout.write(data.model_dump_json(indent=2) + "\n")
        else:
            sys.stdout.write(json.dumps(data, indent=2, default=str) + "\n")
    else:
        if isinstance(data, BaseModel):
            for key, value in data.model_dump().items():
                sys.stdout.write(f"{key}: {value}\n")
        else:
            sys.stdout.write(str(data) + "\n")


def output_error(code: str, message: str, fmt: OutputFormat) -> None:
    from clo.models.cli import CLIError

    if fmt == OutputFormat.json:
        err = CLIError(code=code, message=message)
        sys.stderr.write(err.model_dump_json() + "\n")
    else:
        sys.stderr.write(f"Error: {message}\n")
    raise typer.Exit(1)
