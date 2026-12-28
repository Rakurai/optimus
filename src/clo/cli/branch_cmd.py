"""Branch from a recorded iteration through the caller contract."""

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, fail, load_request, output_result
from clo.core.activity import BusyError, writer
from clo.core.iteration_store import InvalidBranchError, UnknownIterationError, create_branch
from clo.core.project_store import (
    ArtifactCopyError,
    NotAProjectError,
    ProjectRecordError,
    read_project,
)
from clo.models.caller import BranchRequest, Error


@app.command()
def branch(
    request: Annotated[
        str, typer.Option("--request", help="Path to a BranchRequest JSON file, or - for stdin")
    ],
    project: Annotated[
        str | None, typer.Option("--project", help="Project folder (default: current directory)")
    ] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Create a branch from an iteration, carrying its history through that iteration."""
    req = load_request(request, BranchRequest)
    root = (Path(project) if project else Path.cwd()).resolve()
    try:
        with writer(root):
            create_branch(root, req.iteration, req.name)
        result = read_project(root)
    except NotAProjectError as e:
        fail("NOT_A_PROJECT", str(e))
    except BusyError as e:
        typer.echo(Error(code="BUSY", message=str(e)).model_dump_json(), err=True)
        raise typer.Exit(1) from e
    except UnknownIterationError as e:
        fail("NOT_FOUND", str(e))
    except InvalidBranchError as e:
        fail("INVALID_REQUEST", str(e), {e.field: str(e)})
    except (ProjectRecordError, ArtifactCopyError) as e:
        fail("FAILED", str(e))
    output_result(result, output)
