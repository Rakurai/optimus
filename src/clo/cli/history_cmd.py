from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.abandon_render import format_detail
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
from clo.core.git_ops import get_experiment_log, resolve_commit


@app.command()
def history(
    branch: Annotated[str, typer.Option(help="Branch whose cards to list")],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """List the cards recorded on a branch, oldest first."""
    base = Path(get_plugin_dir(plugin_dir))
    if resolve_commit(branch, cwd=base) is None:
        output_error("BRANCH_NOT_FOUND", f"Branch not found: {branch}", output)
        return

    records = get_experiment_log(branch, cwd=base)

    if output == OutputFormat.json:
        output_result(
            [record_json(r, evidence_available(r.evidence_ref, base)) for r in records], output
        )
        return
    if not records:
        typer.echo("No cards found.")
        return
    for r in records:
        if r.outcome == "abandoned":
            at = f" at {r.abandon_stage}" if r.abandon_stage else ""
            typer.echo(
                f"[!] {r.commit_sha[:7]} {r.experiment_id}: abandoned{at} ({r.abandon_reason}) "
                f"— {format_detail(r)}"
            )
            continue
        score = "unscored" if r.primary_after is None else f"{r.primary_metric}: {r.primary_after:g}"
        typer.echo(
            f"[+] {r.commit_sha[:7]} {r.experiment_id}: {r.hypothesis} ({score})"
            f"{constraints_suffix(r.constraints)}"
        )
