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
from clo.core.plugin_context import PluginContext, PluginError
from clo.core.run_loop import RunConfig, optimize


@app.command(name="optimize")
def optimize_cmd(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
    run_id: str = typer.Option("", help="Override run ID"),
) -> None:
    """Run the optimization loop."""
    base = Path(get_plugin_dir(plugin_dir))

    try:
        ctx = PluginContext.load(base)
    except PluginError as e:
        output_error(e.code, e.message, output)
        return

    from clo.adapters.registry import load_adapter

    config = RunConfig(
        plugin_ctx=ctx,
        adapter=load_adapter(ctx.manifest, ctx.policy),
        run_id=run_id or None,
        json_output=(output == OutputFormat.json),
    )

    result = optimize(config)
    output_result(result, output)
