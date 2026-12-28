from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, fail, load_request, output_result
from clo.core.iteration_store import PageOutOfRangeError, UnknownBranchError, read_history
from clo.core.project_store import ArtifactCopyError, NotAProjectError, ProjectRecordError
from clo.models.caller import HistoryRequest


@app.command()
def history(
    request: Annotated[
        str, typer.Option("--request", help="Path to a HistoryRequest JSON file, or - for stdin")
    ],
    project: Annotated[
        str | None, typer.Option("--project", help="Project folder (default: current directory)")
    ] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """List a branch's iterations, newest first, one page at a time."""
    req = load_request(request, HistoryRequest)
    try:
        result = read_history(Path(project) if project else Path.cwd(), req.branch, req.page)
    except NotAProjectError as e:
        fail("NOT_A_PROJECT", str(e))
    except UnknownBranchError as e:
        fail("NOT_FOUND", str(e))
    except PageOutOfRangeError as e:
        fail("INVALID_REQUEST", str(e), {e.field: str(e)})
    except (ProjectRecordError, ArtifactCopyError) as e:
        fail("FAILED", str(e))
    output_result(result, output)
