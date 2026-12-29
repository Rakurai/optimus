"""Discard a branch or an ended unselected exploration through the caller contract."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import typer
from pydantic import TypeAdapter, ValidationError

from clo.cli.app import OutputFormat, OutputOption, app, fail, output_result
from clo.core.activity import BusyError, writer
from clo.core.discard import InvalidDiscardError, ReservedError, discard_branch, discard_exploration
from clo.core.iteration_store import UnknownBranchError, UnknownIterationError
from clo.core.project_store import (
    ArtifactCopyError,
    NotAProjectError,
    ProjectRecordError,
    read_project,
)
from clo.models.caller import DiscardBranch, DiscardRequest, Error


def _busy(message: str) -> None:
    typer.echo(Error(code="BUSY", message=message).model_dump_json(), err=True)
    raise typer.Exit(1)


@app.command()
def discard(
    request: Annotated[
        str, typer.Option("--request", help="Path to a DiscardRequest JSON file, or - for stdin")
    ],
    project: Annotated[
        str | None, typer.Option("--project", help="Project folder (default: current directory)")
    ] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Discard a non-default branch or an ended unselected exploration."""
    try:
        text = sys.stdin.read() if request == "-" else Path(request).read_text()
        req: DiscardRequest = TypeAdapter[DiscardRequest](DiscardRequest).validate_json(text)
    except ValidationError as e:
        fields = {".".join(str(p) for p in err["loc"]) or "request": err["msg"] for err in e.errors()}
        fail("INVALID_REQUEST", "The request is not valid.", fields)
    except (OSError, UnicodeDecodeError) as e:
        fail("INVALID_REQUEST", f"Cannot read the request: {e}", {"request": str(e)})
    root = (Path(project) if project else Path.cwd()).resolve()
    try:
        with writer(root):
            if isinstance(req, DiscardBranch):
                discard_branch(root, req.branch)
            else:
                discard_exploration(root, req.exploration)
        result = read_project(root)
    except NotAProjectError as e:
        fail("NOT_A_PROJECT", str(e))
    except (BusyError, ReservedError) as e:
        _busy(str(e))
    except (UnknownBranchError, UnknownIterationError) as e:
        fail("NOT_FOUND", str(e))
    except InvalidDiscardError as e:
        fail("INVALID_REQUEST", str(e), {e.field: str(e)})
    except (ProjectRecordError, ArtifactCopyError, OSError) as e:
        fail("FAILED", str(e))
    output_result(result, output)
