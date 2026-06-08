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
    if result.halt is not None:
        # The chain halted on an infrastructure or Role-level failure
        # (PRD #17 Slice 1 / ADR-0009). Exit 2 so orchestration layers
        # (cron, CI, runbooks) can distinguish halt-the-chain conditions
        # from model-output quality failures (which would surface as
        # ``max_abandoned_iterations reached``). Dispatch on the typed
        # ``halt`` field — no string matching on ``stop_reason``.
        from clo.core.run_loop import ObserverHalt as _ObserverHaltSignal
        from clo.core.run_loop import RoleHalt as _RoleHaltSignal

        halt = result.halt
        if isinstance(halt, _RoleHaltSignal):
            code = "role_halt"
            message = (
                f"Role {halt.role!r} could not produce valid structured output "
                f"({halt.envelope.reason})"
            )
        elif isinstance(halt, _ObserverHaltSignal):
            code = "observer_halt"
            message = halt.message
        else:
            code = "transient_halt"
            message = halt.message
        if output == OutputFormat.json:
            from clo.models.cli import CLIError

            err = CLIError(code=code, message=message)
            typer.echo(err.model_dump_json(), err=True)
        else:
            typer.echo(f"Error: {code}: {message}", err=True)
        raise typer.Exit(code=2)
    output_result(result, output)
