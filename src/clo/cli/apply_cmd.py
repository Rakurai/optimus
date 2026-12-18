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
from clo.core.experiment_history import (
    NoImprovement,
    derive_apply_target,
    derive_baseline,
    derive_experiment_log,
)
from clo.core.git_ops import GitError, get_raw_experiment_commits, install_surface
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
) -> None:
    """Install the best eligible experiment's surface.

    Installs it when it strictly beats an eligible baseline.

    When the baseline is ineligible, installs it whatever its score.

    Otherwise reports that nothing improved and changes nothing.
    """
    base = Path(get_plugin_dir(plugin_dir))

    try:
        branch = find_latest_experiment_branch(base)
    except NoBranchesError as e:
        output_error(e.code, e.message, output)
        return

    try:
        ctx = PluginContext.load(base)
    except PluginError as e:
        output_error(e.code, e.message, output)
        return
    assert ctx.policy is not None
    policy = ctx.policy

    raw = get_raw_experiment_commits(branch, cwd=base)
    baseline = derive_baseline(raw)
    target = derive_apply_target(derive_experiment_log(raw), baseline, policy)
    if target is None or baseline is None:
        output_error(
            "NO_BASELINE_RECORD",
            f"Branch {branch} has no recorded baseline, so strict improvement "
            "over the baseline cannot be established.",
            output,
        )
        return

    metric = policy.objective.primary_metric

    if isinstance(target, NoImprovement):
        if output == OutputFormat.json:
            output_result(
                {
                    "applied": False,
                    "reason": "no_improvement",
                    "branch": branch,
                    "primary_metric": metric,
                    "baseline_score": target.baseline_score,
                    "best_experiment": target.best.experiment_id if target.best else None,
                    "best_score": target.best_score,
                    "detail": target.detail,
                },
                output,
            )
        else:
            typer.echo(f"No experiment improved on the baseline ({target.baseline_score}).")
            if "infeasible" in target.detail:
                typer.echo(target.detail)
        return

    try:
        written, deleted = install_surface(target.commit_sha, ctx.manifest.surface, cwd=base)
    except GitError as e:
        output_error("APPLY_FAILED", f"Failed to apply: {e}", output)
        return

    if output == OutputFormat.json:
        output_result(
            {
                "applied": True,
                "experiment": target.experiment_id,
                "commit": target.commit_sha,
                "branch": branch,
                "primary_metric": metric,
                "baseline_score": baseline.primary_score,
                "primary_after": target.primary_after,
                "written": written,
                "deleted": deleted,
            },
            output,
        )
    else:
        typer.echo(
            f"Applied {target.experiment_id} from {branch}: "
            f"{baseline.primary_score} -> {target.primary_after}"
        )
