from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.abandon_render import format_detail, measured_parent_text
from clo.cli.app import (
    OutputFormat,
    OutputOption,
    PluginDirOption,
    app,
    get_plugin_dir,
    output_error,
    output_result,
)
from clo.cli.constraint_render import constraints_suffix
from clo.cli.evidence import evidence_available
from clo.cli.record_json import record_json
from clo.core.git_ops import get_experiment_log
from clo.core.plugin_context import PluginError, resolve_run_branch


@app.command()
def history(
    plugin_dir: PluginDirOption = "",
    run: Annotated[str | None, typer.Option(help="Run id to read (default: latest run)")] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """List all experiments on the latest run branch, or on the run named by --run."""
    base = Path(get_plugin_dir(plugin_dir))

    try:
        branch = resolve_run_branch(base, run)
    except PluginError as e:
        output_error(e.code, e.message, output)
        return

    records = get_experiment_log(branch, cwd=base)

    if output == OutputFormat.json:
        output_result(
            [record_json(r, evidence_available(r.evidence_ref, base)) for r in records], output
        )
    else:
        if not records:
            typer.echo("No experiments found.")
            return
        for r in records:
            if r.outcome == "abandoned":
                at = f" at {r.abandon_stage}" if r.abandon_stage else ""
                typer.echo(
                    f"[!] {r.experiment_id}: abandoned{at} ({r.abandon_reason}), "
                    f"measured parent {measured_parent_text(r, short=True)} — {format_detail(r)}"
                )
                continue
            typer.echo(
                f"[+] {r.experiment_id}: {r.hypothesis} ({r.primary_metric}: {r.primary_before} → {r.primary_after})"
                f"{constraints_suffix(r.constraints)}"
            )
