from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, fail, load_request, output_result
from clo.core.forms import FormError, FormRequestError, build_form
from clo.core.iteration_store import UnknownBranchError, UnknownIterationError
from clo.core.plugin_discovery import PluginLoadError, UnknownPluginError
from clo.core.project_store import ArtifactCopyError, NotAProjectError, ProjectRecordError
from clo.models.caller import SchemaRequest


@app.command()
def schema(
    request: Annotated[
        str, typer.Option("--request", help="Path to a SchemaRequest JSON file, or - for stdin")
    ],
    project: Annotated[
        str | None, typer.Option("--project", help="Project folder (default: current directory)")
    ] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show the form for an action: its fields, defaults, limits, inputs and row kinds."""
    req = load_request(request, SchemaRequest)
    try:
        result = build_form(Path(project) if project else Path.cwd(), req)
    except FormRequestError as e:
        fail("INVALID_REQUEST", str(e), {e.field: str(e)})
    except NotAProjectError as e:
        fail("NOT_A_PROJECT", str(e))
    except (UnknownBranchError, UnknownIterationError) as e:
        fail("NOT_FOUND", str(e))
    except (
        FormError,
        UnknownPluginError,
        PluginLoadError,
        ProjectRecordError,
        ArtifactCopyError,
    ) as e:
        fail("FAILED", str(e))
    output_result(result, output)
