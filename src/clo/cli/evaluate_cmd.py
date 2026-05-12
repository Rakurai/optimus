from __future__ import annotations

from pathlib import Path

from clo.adapters.cli_process import CLIProcessAdapter
from clo.cli.app import (
    OutputFormat,
    OutputOption,
    PluginDirOption,
    app,
    get_plugin_dir,
    output_error,
    output_result,
)
from clo.core.plugin_context import PluginContext, PluginError
from clo.models.evaluation import ExecutionConfig


@app.command()
def evaluate(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Run the evaluator against current plugin state (no git ops)."""
    base = Path(get_plugin_dir(plugin_dir))

    try:
        ctx = PluginContext.load_manifest_only(base)
    except PluginError as e:
        output_error(e.code, e.message, output)
        return

    adapter = CLIProcessAdapter()
    config = ExecutionConfig(
        policy_path=ctx.paths.policy,
        trace_dir=ctx.paths.trace_dir,
    )
    result = adapter.run_and_evaluate(base, ctx.manifest, config)
    output_result(result, output)
