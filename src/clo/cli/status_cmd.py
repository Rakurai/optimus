from __future__ import annotations

from pathlib import Path

import yaml

from clo.cli.app import (
    OutputFormat,
    OutputOption,
    PluginDirOption,
    app,
    get_plugin_dir,
    output_error,
    output_result,
)
from clo.core.git_ops import GitError, run_git
from clo.core.run_loop import derive_run_state
from clo.models.policy import Policy


@app.command()
def status(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show current run state, best metrics, experiment count."""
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

    policy_path = base / "clo" / "policy.yaml"
    if not policy_path.exists():
        output_error("POLICY_NOT_FOUND", "Policy not found.", output)
        return

    policy = Policy.model_validate(yaml.safe_load(policy_path.read_text()))
    state = derive_run_state(branch, policy, cwd=base)
    output_result(state, output)
