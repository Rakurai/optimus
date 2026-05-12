from __future__ import annotations

import contextlib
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
from clo.core.plugin_context import (
    NoBranchesError,
    PluginContext,
    PluginError,
    find_latest_experiment_branch,
)


@app.command(name="apply")
def apply_cmd(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
    include_memory: bool = typer.Option(False, "--include-memory", help="Also apply memory files"),
) -> None:
    """Apply best experiment's changes to working tree."""
    base = Path(get_plugin_dir(plugin_dir))

    try:
        branch = find_latest_experiment_branch(base)
    except NoBranchesError as e:
        output_error(e.code, e.message, output)
        return

    experiments = get_experiment_log(branch, cwd=base)

    try:
        loaded_ctx = PluginContext.load(base)
    except PluginError:
        from clo.models.policy import Policy

        policy = Policy(objective={"primary_metric": "accuracy"})
    else:
        assert loaded_ctx.policy is not None
        policy = loaded_ctx.policy

    from clo.core.experiment_history import derive_best_experiment

    best = derive_best_experiment(experiments, policy)
    if not best:
        output_error("NO_BEST", "No passing experiments found.", output)
        return

    exclude_paths = ["clo/traces/"]
    if not include_memory:
        exclude_paths.append("clo/memory/")

    try:
        run_git(
            "checkout",
            best.commit_sha,
            "--",
            ".",
            cwd=base,
        )
        for exclude in exclude_paths:
            with contextlib.suppress(GitError):
                run_git("checkout", "HEAD", "--", exclude, cwd=base)
    except GitError as e:
        output_error("APPLY_FAILED", f"Failed to apply: {e}", output)
        return

    if output == OutputFormat.json:
        output_result(
            {
                "applied": True,
                "experiment": best.experiment_id,
                "commit": best.commit_sha,
                "branch": branch,
            },
            output,
        )
    else:
        typer.echo(f"Applied {best.experiment_id} from {branch}")
