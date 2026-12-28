"""Start explorations and adopt an operator-selected result."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, fail, load_request, output_result
from clo.core.activity import BusyError, writer
from clo.core.explorations import load_search, read_exploration, reserved, save
from clo.core.forms import validate_optimize
from clo.core.iteration_store import UnknownIterationError, set_current
from clo.core.project_store import NotAProjectError
from clo.models.caller import ApplyRequest, Error, OptimizeRequest


@contextmanager
def _write(root: Path) -> Iterator[None]:
    try:
        with writer(root):
            yield
    except typer.Exit:
        raise
    except NotAProjectError as exc:
        fail("NOT_A_PROJECT", str(exc))
    except UnknownIterationError as exc:
        fail("NOT_FOUND", str(exc))
    except BusyError as exc:
        typer.echo(Error(code="BUSY", message=str(exc)).model_dump_json(), err=True)
        raise typer.Exit(1) from exc
    except Exception as exc:
        fail("FAILED", str(exc))


@app.command()
def optimize(
    request: Annotated[str, typer.Option("--request")],
    project: Annotated[Path, typer.Option("--project")] = Path("."),
    output: OutputOption = OutputFormat.text,
) -> None:
    """Explore a goal on a branch with a finite try budget."""
    from clo.core.optimize import optimize as explore

    req = load_request(request, OptimizeRequest)
    root = project.resolve()
    with _write(root):
        if reserved(root, req.branch):
            raise BusyError(root)
        errors = validate_optimize(root, req)
        if errors:
            fail("INVALID_REQUEST", "Correct the indicated fields.", errors)
        result = explore(root, req)
    if result.state == "failed":
        typer.echo(
            Error(
                code="FAILED", message=result.error or "Exploration failed", exploration=result.id
            ).model_dump_json(),
            err=True,
        )
        raise typer.Exit(1)
    output_result(read_exploration(root, result.id), output)


@app.command()
def apply(
    request: Annotated[str, typer.Option("--request")],
    project: Annotated[Path, typer.Option("--project")] = Path("."),
    output: OutputOption = OutputFormat.text,
) -> None:
    """Adopt a choice without executing it again."""
    req = load_request(request, ApplyRequest)
    root = project.resolve()
    with _write(root):
        search = load_search(root, req.exploration)
        if req.iteration not in read_exploration(root, search.id).choices:
            fail(
                "INVALID_REQUEST",
                "Choose an available result.",
                {"iteration": "Unavailable choice"},
            )
        set_current(root, search.branch, req.iteration)
        save(root, search.model_copy(update={"selected": req.iteration}))
    output_result(read_exploration(root, search.id), output)
