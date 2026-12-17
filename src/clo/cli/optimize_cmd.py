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
from clo.core.endpoint import EndpointError
from clo.core.git_ops import DirtySurfaceError
from clo.core.plugin_context import PluginContext, PluginError
from clo.core.run_loop import RunConfig, optimize


@app.command(name="optimize")
def optimize_cmd(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
    run_id: str = typer.Option("", help="Override run ID"),
    from_rev: str = typer.Option(
        "", "--from", help="Start a new run from the surface at this revision (default HEAD)"
    ),
    policy: str = typer.Option(
        "", "--policy", help="Use this policy file for a new run instead of clo/policy.yaml"
    ),
) -> None:
    """Run the optimization loop."""
    base = Path(get_plugin_dir(plugin_dir))

    try:
        ctx = PluginContext.load(base, Path(policy) if policy else None)
    except PluginError as e:
        output_error(e.code, e.message, output)
        return

    from clo.adapters.registry import load_adapter
    from clo.core.git_ops import (
        branch_exists,
        experiment_branch_name,
        generate_run_id,
        resolve_commit,
    )

    effective_run_id = run_id or generate_run_id()
    if (from_rev or policy) and branch_exists(
        experiment_branch_name(effective_run_id), cwd=base
    ):
        output_error(
            "RUN_EXISTS",
            f"Run {effective_run_id} already exists; --from and --policy apply only to a new run",
            output,
        )
        return
    from_sha: str | None = None
    if from_rev:
        from_sha = resolve_commit(from_rev, cwd=base)
        if from_sha is None:
            output_error("INVALID_REV", f"Revision does not name a commit: {from_rev}", output)
            return
    config = RunConfig(
        plugin_ctx=ctx,
        adapter=load_adapter(ctx.manifest, ctx.policy),
        run_id=effective_run_id,
        json_output=(output == OutputFormat.json),
        from_rev=from_sha,
        policy_path=Path(policy) if policy else None,
    )

    try:
        result = optimize(config)
    except DirtySurfaceError as e:
        output_error("DIRTY_SURFACE", str(e), output, {"paths": e.paths})
        return
    except EndpointError as e:
        output_error(e.code, e.message, output)
        return
    except KeyboardInterrupt:
        message = (
            "Interrupted: the current iteration was discarded and nothing was recorded "
            f"for it. Continue with: clo optimize --run-id {effective_run_id}"
        )
        if output == OutputFormat.json:
            from clo.models.cli import CLIError

            typer.echo(CLIError(code="interrupted", message=message).model_dump_json(), err=True)
        else:
            typer.echo(message, err=True)
        raise typer.Exit(code=130) from None
    if result.halt is not None:
        # The chain halted on an infrastructure or Role-level failure
        # (PRD #17 Slice 1 / ADR-0009). Exit 2 so orchestration layers
        # (cron, CI, runbooks) can distinguish halt-the-chain conditions
        # from model-output quality failures (which would surface as
        # ``max_abandoned_iterations reached``). Dispatch on the typed
        # ``halt`` field — no string matching on ``stop_reason``.
        from clo.core.run_loop import ConversationHalt as _ConversationHaltSignal
        from clo.core.run_loop import ObserverHalt as _ObserverHaltSignal
        from clo.core.run_loop import RoleHalt as _RoleHaltSignal

        halt = result.halt
        details: dict[str, object] | None = None
        if isinstance(halt, _RoleHaltSignal):
            code = "role_halt"
            message = (
                f"Role {halt.role!r} could not produce valid structured output "
                f"({halt.envelope.reason})"
            )
        elif isinstance(halt, _ConversationHaltSignal):
            code = "conversation_halt"
            message = f"{halt.message} (halt kind: {halt.halt_kind})"
            details = {"halt_kind": halt.halt_kind}
        elif isinstance(halt, _ObserverHaltSignal):
            code = "observer_halt"
            message = halt.message
        else:
            code = "transient_halt"
            message = halt.message
        if output == OutputFormat.json:
            from clo.models.cli import CLIError

            err = CLIError(code=code, message=message, details=details)
            typer.echo(err.model_dump_json(), err=True)
        else:
            typer.echo(f"Error: {code}: {message}", err=True)
        raise typer.Exit(code=2)
    output_result(result, output)
