from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from clo.adapters.base_adapter import PlatformFailure
from clo.adapters.registry import AdapterLoadError, load_adapter
from clo.cli.app import (
    OutputFormat,
    OutputOption,
    PluginDirOption,
    app,
    get_plugin_dir,
    output_error,
    output_result,
)
from clo.core.directed import DirectedError, review
from clo.core.git_ops import GitError
from clo.core.plugin_context import PluginError
from clo.models.directed import DirectedReview

direct_app = typer.Typer(name="direct", no_args_is_help=True, help="Review one exact change.")
app.add_typer(direct_app, name="direct")


def render_review(doc: DirectedReview) -> str:
    lines = [
        f"Base: {doc.base.commit} (requested '{doc.base.requested}')",
        f"Project head: {doc.project_head}",
        f"Request: {json.dumps(doc.request, sort_keys=True)}",
        "",
        f"Actual change ({len(doc.difference.files)} file(s)):",
        *(f"  {f.change} {f.path}" for f in doc.difference.files),
        "",
        doc.difference.diff,
        "",
        f"Protected files: {len(doc.protected)} outside the scope, each digest recorded",
        "Allowed paths: " + (", ".join(doc.scope.allowed_paths) or "(none)"),
        "Inputs:",
        *(f"  {i.slot}: {i.path} sha256 {i.sha256}" for i in doc.inputs),
        "Settings:",
        *(f"  {name} = {value}" for name, value in sorted(doc.settings.items())),
        "Seed: " + ", ".join(f"{k} {v}" for k, v in doc.seed.items()),
        f"Expected work: {doc.expected_work.submissions} submission(s), "
        f"{doc.expected_work.replicas} replica(s), {doc.expected_work.outputs} output(s)",
        f"Candidate: {doc.candidate_digest}",
        "",
    ]
    if doc.blockers:
        lines.append("Blockers (this candidate cannot be authorized):")
        lines.extend(f"  [{b.code}] {b.message}" for b in doc.blockers)
    else:
        lines.append("No blockers.")
    lines.append("Nothing was submitted; the project was not changed.")
    return "\n".join(lines)


@direct_app.command("review")
def review_cmd(
    base: Annotated[str, typer.Option("--base", help="Commit to start from, however old")],
    request: Annotated[str, typer.Option("--request", help="JSON file describing the change")],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show the exact change a request makes on BASE and what executing it would do.

    Nothing is submitted, and the checkout, refs and ignored files stay as they are.
    """
    project = Path(get_plugin_dir(plugin_dir))
    try:
        document = json.loads(Path(request).read_text())
    except (OSError, ValueError) as e:
        output_error("REQUEST_INVALID", f"Cannot read the request file: {e}", output)
        return
    if not isinstance(document, dict):
        output_error("REQUEST_INVALID", "The request must be a JSON object", output)
        return
    try:
        result = review(project, base, document, load_adapter)
    except (PluginError, DirectedError, PlatformFailure) as e:
        output_error(e.code, e.message, output)
        return
    except AdapterLoadError as e:
        output_error("ADAPTER_LOAD_FAILED", str(e), output)
        return
    except GitError as e:
        output_error("GIT_FAILED", str(e), output)
        return
    if output == OutputFormat.json:
        output_result(result, output)
    else:
        typer.echo(render_review(result))
