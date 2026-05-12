from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import (
    OutputFormat,
    OutputOption,
    PluginDirOption,
    app,
    get_plugin_dir,
    output_error,
    output_result,
)
from clo.core.git_ops import GitError, get_commit_diff, get_experiment_log, run_git


@app.command()
def show(
    experiment_id: Annotated[str, typer.Argument(help="Experiment ID (e.g., exp-001)")],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show one experiment's full details + diff."""
    base = Path(get_plugin_dir(plugin_dir))

    try:
        branches_output = run_git("branch", "--list", "clo/experiments/*", cwd=base)
    except GitError:
        output_error("NO_EXPERIMENTS", "No experiment branches found.", output)
        return

    branches = [b.strip().lstrip("* ") for b in branches_output.splitlines() if b.strip()]
    if not branches:
        output_error("NO_EXPERIMENTS", "No experiment branches found.", output)
        return

    branch = branches[-1]
    records = get_experiment_log(branch, cwd=base)
    match = [r for r in records if r.experiment_id == experiment_id]

    if not match:
        output_error("NOT_FOUND", f"Experiment '{experiment_id}' not found.", output)
        return

    record = match[0]
    diff = ""
    if record.commit_sha:
        try:
            diff = get_commit_diff(record.commit_sha, cwd=base)
        except GitError:
            pass

    if output == OutputFormat.json:
        data = record.model_dump()
        data["diff"] = diff
        output_result(data, output)
    else:
        typer.echo(f"Experiment: {record.experiment_id}")
        typer.echo(f"Passed: {record.passed}")
        typer.echo(f"Hypothesis: {record.hypothesis}")
        typer.echo(f"Change: {record.change_description}")
        typer.echo(
            f"Primary: {record.primary_metric} {record.primary_before} → {record.primary_after}"
        )
        typer.echo(f"Lesson: {record.lesson}")
        if diff:
            typer.echo(f"\nDiff:\n{diff}")
