from __future__ import annotations

import shlex
from pathlib import Path

import typer

from clo.adapters.base_adapter import OutputClaimError
from clo.cli.app import (
    OutputFormat,
    OutputOption,
    PluginDirOption,
    app,
    get_plugin_dir,
    output_error,
    output_result,
)
from clo.core.domain_search import GrantUnsupportedError
from clo.core.endpoint import EndpointError
from clo.core.git_ops import DirtySurfaceError
from clo.core.plugin_context import PluginContext, PluginError
from clo.core.run_loop import InfrastructureHalt, IntegrityHalt, RunConfig, optimize
from clo.core.secrets import DeclarationError


def _how_to_continue(
    run_id: str, plugin_dir: str, from_rev: str, policy: str, base: Path
) -> str:
    """The command that continues ``run_id``, shell-quoted from the supplied values.

    ``--from`` and ``--policy`` apply only to a new run, so they are repeated only while the run
    has no branch (a baseline that failed before it recorded one) and the retry starts it again.
    """
    from clo.core.git_ops import branch_exists, experiment_branch_name

    parts = ["clo", "optimize", "--run-id", run_id]
    if plugin_dir:
        parts += ["--plugin-dir", plugin_dir]
    startup = [
        arg for flag, value in (("--from", from_rev), ("--policy", policy)) if value
        for arg in (flag, value)
    ]
    if startup and not branch_exists(experiment_branch_name(run_id), cwd=base):
        command = shlex.join([*parts, *startup])
        return f"No run branch exists yet; start the run again with: {command}"
    return f"Continue with: {shlex.join(parts)}"


@app.command(name="optimize")
def optimize_cmd(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
    run_id: str = typer.Option("", help="Name a new run or continue this one"),
    from_rev: str = typer.Option(
        "", "--from", help="Start a new run from the surface at this revision (default HEAD)"
    ),
    policy: str = typer.Option(
        "", "--policy", help="Use this policy file for a new run instead of clo/policy.yaml"
    ),
) -> None:
    """Run the optimization loop on a committed surface.

    Needs the credential named by the policy's optimizer.api_key_env.

    Exit 0 means the run ended. An aborted run also exits 0, so read status and stop_reason.

    Exit 1 means the command refused to start. Nothing was measured.

    Exit 2 means a halt and exit 130 an interrupt. Neither records the current iteration.

    Continue either with --run-id.
    """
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
    )

    try:
        result = optimize(config)
    except DeclarationError as e:
        output_error(e.code, e.message, output, {"problems": e.problems})
        return
    except DirtySurfaceError as e:
        output_error("DIRTY_SURFACE", str(e), output, {"paths": e.paths})
        return
    except (EndpointError, GrantUnsupportedError, OutputClaimError) as e:
        output_error(e.code, e.message, output)
        return
    except KeyboardInterrupt:
        message = (
            "Interrupted: the current iteration was discarded and nothing was recorded "
            f"for it. {_how_to_continue(effective_run_id, plugin_dir, from_rev, policy, base)}"
        )
        if output == OutputFormat.json:
            from clo.models.cli import CLIError

            typer.echo(CLIError(code="interrupted", message=message).model_dump_json(), err=True)
        else:
            typer.echo(message, err=True)
        raise typer.Exit(code=130) from None
    if result.halt is not None:
        # The run halted (conversation, infrastructure or integrity). Exit 2 so orchestration
        # layers (cron, CI, runbooks) can tell a halt from model-output quality failures (which
        # surface as ``max_abandoned_iterations reached``).
        halt = result.halt
        if isinstance(halt, IntegrityHalt):
            code, message, details = "integrity_halt", halt.message, None
        elif isinstance(halt, InfrastructureHalt):
            code, message, details = "infrastructure_halt", halt.message, None
        else:
            code = "conversation_halt"
            message = f"{halt.message} (halt kind: {halt.halt_kind})"
            details = {"halt_kind": halt.halt_kind}
        message = (
            f"{message.rstrip('.')}. Nothing was recorded for the iteration in flight. "
            f"Fix the cause first. "
            f"{_how_to_continue(effective_run_id, plugin_dir, from_rev, policy, base)}"
        )
        if output == OutputFormat.json:
            from clo.models.cli import CLIError

            err = CLIError(code=code, message=message, details=details)
            typer.echo(err.model_dump_json(), err=True)
        else:
            typer.echo(f"Error: {code}: {message}", err=True)
        raise typer.Exit(code=2)
    output_result(result, output)
