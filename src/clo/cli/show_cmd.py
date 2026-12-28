from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, fail, load_request, output_result
from clo.core.iteration_store import MalformedIdError, UnknownIterationError, read_item
from clo.core.project_store import ArtifactCopyError, NotAProjectError, ProjectRecordError
from clo.models.caller import ShowRequest


@app.command()
def show(
    request: Annotated[
        str, typer.Option("--request", help="Path to a ShowRequest JSON file, or - for stdin")
    ],
    project: Annotated[
        str | None, typer.Option("--project", help="Project folder (default: current directory)")
    ] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show one recorded iteration or exploration with every fact as stored."""
    req = load_request(request, ShowRequest)
    try:
        result = read_item(Path(project) if project else Path.cwd(), req.id)
    except NotAProjectError as e:
        fail("NOT_A_PROJECT", str(e))
    except UnknownIterationError as e:
        fail("NOT_FOUND", str(e))
    except MalformedIdError as e:
        fail("INVALID_REQUEST", str(e), {e.field: str(e)})
    except (ProjectRecordError, ArtifactCopyError) as e:
        fail("FAILED", str(e))
    output_result(result, output)
