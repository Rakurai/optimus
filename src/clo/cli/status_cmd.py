from __future__ import annotations

from pathlib import Path

from clo.cli.app import (
    OutputFormat,
    OutputOption,
    PluginDirOption,
    app,
    get_plugin_dir,
    output_error,
    output_result,
)
from clo.core.plugin_context import (
    NoBranchesError,
    PluginContext,
    PluginError,
    find_latest_experiment_branch,
)
from clo.core.run_loop import derive_run_state


@app.command()
def status(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show current run state, best metrics, experiment count."""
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

    if ctx.policy is None:
        output_error("NO_POLICY", "No policy loaded", output)
        return
    state = derive_run_state(branch, ctx.policy, cwd=base)
    output_result(state, output)
