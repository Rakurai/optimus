from __future__ import annotations

import contextlib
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
from clo.cli.constraint_render import constraint_lines
from clo.core.git_ops import GitError, get_commit_diff, get_experiment_log
from clo.core.plugin_context import PluginError, resolve_run_branch


@app.command()
def show(
    experiment_id: Annotated[str, typer.Argument(help="Experiment ID (e.g., exp-001)")],
    plugin_dir: PluginDirOption = "",
    run: Annotated[str | None, typer.Option(help="Run id to read (default: latest run)")] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show one experiment's full details + diff, from the latest run or the one named by --run."""
    base = Path(get_plugin_dir(plugin_dir))

    try:
        branch = resolve_run_branch(base, run)
    except PluginError as e:
        output_error(e.code, e.message, output)
        return

    records = get_experiment_log(branch, cwd=base)
    match = [r for r in records if r.experiment_id == experiment_id]

    if not match:
        output_error("NOT_FOUND", f"Experiment '{experiment_id}' not found.", output)
        return

    record = match[0]
    diff = ""
    if record.commit_sha:
        with contextlib.suppress(GitError):
            diff = get_commit_diff(record.commit_sha, cwd=base)

    if output == OutputFormat.json:
        data = record.model_dump()
        data["diff"] = diff
        output_result(data, output)
    else:
        typer.echo(f"Experiment: {record.experiment_id}")
        typer.echo(f"Outcome: {record.outcome}")
        if record.outcome == "abandoned":
            typer.echo(f"Stage: {record.abandon_stage}")
            typer.echo(f"Reason: {record.abandon_reason}")
            typer.echo(f"Measured parent: {measured_parent_text(record, short=False)}")
            typer.echo(f"Detail: {format_detail(record)}")
        else:
            typer.echo(f"Hypothesis: {record.hypothesis}")
            typer.echo(f"Change: {record.change_description}")
            typer.echo(
                f"Primary: {record.primary_metric} {record.primary_before} → {record.primary_after}"
            )
            for line in constraint_lines(record.constraints, record.evidence_ref):
                typer.echo(line)
            typer.echo(f"Lesson: {record.lesson}")
        if diff:
            typer.echo(f"\nDiff:\n{diff}")
