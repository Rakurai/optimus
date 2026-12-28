"""Additional run of a recorded iteration through the caller contract."""

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, fail, load_request, output_result
from clo.core.activity import BusyError, writer
from clo.core.iteration_store import MalformedIdError, UnknownIterationError, read_iteration
from clo.core.project_store import NotAProjectError
from clo.models.caller import Error, RunRequest


@app.command()
def run(
    request: Annotated[str, typer.Option("--request")],
    project: Annotated[Path, typer.Option("--project")] = Path("."),
    output: OutputOption = OutputFormat.text,
) -> None:
    """Add samples to an iteration and return it with the new run."""
    from clo.core.change import additional

    req = load_request(request, RunRequest)
    root = project.resolve()
    try:
        with writer(root):
            result, new = additional(root, req)
    except typer.Exit:
        raise
    except NotAProjectError as e:
        fail("NOT_A_PROJECT", str(e))
    except (UnknownIterationError, MalformedIdError) as e:
        fail("NOT_FOUND", str(e))
    except BusyError as e:
        typer.echo(Error(code="BUSY", message=str(e)).model_dump_json(), err=True)
        raise typer.Exit(1) from e
    except Exception as e:
        fail("FAILED", str(e))
    if new is not None and new.state == "failed":
        typer.echo(
            Error(
                code="FAILED",
                message=new.error or "Run failed",
                iteration=result.id,
                run=new.id,
            ).model_dump_json(),
            err=True,
        )
        raise typer.Exit(1)
    output_result(read_iteration(root, result.id), output)
