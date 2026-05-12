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
from clo.models.policy import Policy


@app.command(name="apply")
def apply_cmd(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
    include_memory: bool = typer.Option(False, "--include-memory", help="Also apply memory files"),
) -> None:
    """Apply best experiment's changes to working tree."""
    import yaml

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
    experiments = get_experiment_log(branch, cwd=base)

    policy_path = base / "clo" / "policy.yaml"
    if policy_path.exists():
        policy = Policy.model_validate(yaml.safe_load(policy_path.read_text()))
    else:
        policy = Policy(objective={"primary_metric": "accuracy"})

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
            try:
                run_git("checkout", "HEAD", "--", exclude, cwd=base)
            except GitError:
                pass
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
