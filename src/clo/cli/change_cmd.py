"""Directed change through the caller contract."""

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, fail, load_request, output_result
from clo.core.activity import BusyError, writer
from clo.core.explorations import reserved
from clo.core.forms import validate_change
from clo.core.iteration_store import read_iteration
from clo.core.project_store import NotAProjectError
from clo.models.caller import ChangeRequest, Error


@app.command()
def change(
    request: Annotated[str, typer.Option("--request")],
    project: Annotated[Path, typer.Option("--project")] = Path("."),
    output: OutputOption = OutputFormat.text,
) -> None:
    """Make one change and return its completed iteration."""
    from clo.core.change import change as direct

    req = load_request(request, ChangeRequest)
    root = project.resolve()
    try:
        with writer(root):
            if reserved(root, req.branch):
                raise BusyError(root)
            errors = validate_change(root, req)
            if errors:
                fail("INVALID_REQUEST", "Correct the indicated fields.", errors)
            result = direct(root, req)
    except typer.Exit:
        raise
    except NotAProjectError as e:
        fail("NOT_A_PROJECT", str(e))
    except BusyError as e:
        typer.echo(Error(code="BUSY", message=str(e)).model_dump_json(), err=True)
        raise typer.Exit(1) from e
    except Exception as e:
        fail("FAILED", str(e))
    if result.state == "failed":
        typer.echo(
            Error(
                code="FAILED", message=result.error or "Change failed", iteration=result.id
            ).model_dump_json(),
            err=True,
        )
        raise typer.Exit(1)
    output_result(read_iteration(root, result.id), output)
