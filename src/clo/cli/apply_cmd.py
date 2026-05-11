from __future__ import annotations

from pathlib import Path

import typer

from clo.cli.app import OutputFormat, OutputOption, PluginDirOption, app, get_plugin_dir, output_error, output_result
from clo.core.git_ops import GitError, get_experiment_log, run_git


@app.command(name="apply")
def apply_cmd(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
    include_memory: bool = typer.Option(False, "--include-memory", help="Also apply memory files"),
) -> None:
    """Apply best experiment's changes to working tree."""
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

    promoted = [e for e in experiments if e.decision.value == "promoted"]
    if not promoted:
        output_error("NO_PROMOTED", "No promoted experiments found.", output)
        return

    best = promoted[-1]

    exclude_paths = ["clo/traces/"]
    if not include_memory:
        exclude_paths.append("clo/memory/")

    try:
        diff = run_git("diff", f"{best.commit_sha}~1..{best.commit_sha}", cwd=base)
        if diff:
            run_git("apply", "--3way", "--", input_data=None, cwd=base)
    except GitError:
        pass

    try:
        run_git(
            "checkout", best.commit_sha, "--", ".",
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
        output_result({
            "applied": True,
            "experiment": best.experiment_id,
            "commit": best.commit_sha,
            "branch": branch,
        }, output)
    else:
        typer.echo(f"Applied {best.experiment_id} from {branch}")
