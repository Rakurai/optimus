from __future__ import annotations

from pathlib import Path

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
from clo.core.git_ops import GitError, get_experiment_log, run_git


@app.command()
def history(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """List all experiments on the latest run branch."""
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

    if output == OutputFormat.json:
        output_result([r.model_dump() for r in records], output)
    else:
        if not records:
            typer.echo("No experiments found.")
            return
        for r in records:
            marker = "+" if r.passed else "-"
            typer.echo(
                f"[{marker}] {r.experiment_id}: {r.hypothesis} ({r.primary_metric}: {r.primary_before} → {r.primary_after})"
            )
