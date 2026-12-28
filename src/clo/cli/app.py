from __future__ import annotations

import json
import sys
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal, NoReturn

import typer
from pydantic import BaseModel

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
            sys.stdout.write(data.model_dump_json(indent=2, by_alias=True) + "\n")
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


def fail(
    code: Literal["INVALID_REQUEST", "NOT_FOUND", "NOT_A_PROJECT", "FAILED"],
    message: str,
    fields: dict[str, str] | None = None,
) -> NoReturn:
    """Write the caller-contract `Error` to stderr and exit 1."""
    from clo.models.caller import Error, FieldError

    error = Error(
        code=code,
        message=message,
        fields=[FieldError(field=f, message=m) for f, m in (fields or {}).items()],
    )
    typer.echo(error.model_dump_json(), err=True)
    raise typer.Exit(1)


def load_request[T: BaseModel](source: str, model: type[T]) -> T:
    """Read a JSON request from a path or `-` (stdin); a failure is `INVALID_REQUEST`."""
    from pydantic import ValidationError

    try:
        text = sys.stdin.read() if source == "-" else Path(source).read_text()
        return model.model_validate_json(text)
    except ValidationError as e:
        fields = {".".join(str(p) for p in err["loc"]) or "request": err["msg"] for err in e.errors()}
        fail("INVALID_REQUEST", "The request is not valid.", fields)
    except (OSError, UnicodeDecodeError) as e:
        fail("INVALID_REQUEST", f"Cannot read the request: {e}", {"request": str(e)})
