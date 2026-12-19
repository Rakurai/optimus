from __future__ import annotations

import posixpath
from pathlib import Path
from typing import Annotated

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
from clo.core.endpoint import EndpointError
from clo.core.git_ops import (
    BranchInUseError,
    BranchMovedError,
    DirtyCheckoutError,
    branch_exists,
)
from clo.core.plugin_context import PluginContext, PluginError
from clo.core.project_lock import RunInProgressError
from clo.core.run_loop import InfrastructureHalt, RunConfig, optimize
from clo.core.secrets import DeclarationError
from clo.models.experiment import CompletionReason

_POLICY_DEST = "clo/policy.yaml"
_FORBIDDEN = ("clo/output", ".git", ".clo-worktrees")


class _FileError(Exception):
    pass


def _dest(raw: str) -> str:
    """The normalized repository-relative destination, or :class:`_FileError`."""
    path = posixpath.normpath(raw) if raw else "."
    if (
        path in (".", "..")
        or path.startswith(("/", "../"))
        or any(path == f or path.startswith(f"{f}/") for f in _FORBIDDEN)
    ):
        raise _FileError(f"Refusing --file destination {raw!r}: it must be a path inside the repository")
    return path


def _supplied(specs: list[str]) -> tuple[dict[str, bytes], Path | None]:
    """The files ``DEST=SOURCE`` names, and the source of the supplied policy if there is one."""
    files: dict[str, bytes] = {}
    policy_source: Path | None = None
    for spec in specs:
        dest_raw, separator, source = spec.partition("=")
        if not separator or not source:
            raise _FileError(f"--file expects DEST=SOURCE, got {spec!r}")
        dest = _dest(dest_raw)
        try:
            files[dest] = Path(source).read_bytes()
        except OSError as exc:
            raise _FileError(f"Cannot read --file source {source}: {exc.strerror}") from exc
        if dest == _POLICY_DEST:
            policy_source = Path(source)
    return files, policy_source


@app.command(name="optimize")
def optimize_cmd(
    branch: Annotated[str, typer.Option("--branch", help="Existing local branch to commit on")],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
    instruction: Annotated[
        str | None,
        typer.Option(help="Make one change that follows this instruction; omit to run the experiment loop"),
    ] = None,
    experiment: Annotated[
        bool,
        typer.Option(help="With --instruction, run the experiment loop whose first try follows it"),
    ] = False,
    file: Annotated[
        list[str] | None,
        typer.Option(
            "--file",
            help="DEST=SOURCE: write SOURCE's bytes to the repository path DEST in every try and "
            "its commit; repeatable. clo/policy.yaml supplied this way is the run's policy",
        ),
    ] = None,
) -> None:
    """Optimize a named branch: one change with --instruction, else the experiment loop.

    Needs the credential named by the policy's optimizer.api_key_env. The manifest and policy are
    read from the branch tip. Each try commits one card on top of the branch.

    Exit 0: a change was committed, or the experiment stopped on a stop condition.

    Exit 1: the command refused to start, or a change ended with no commit.

    Exit 2: a halt. Exit 130: an interrupt. A try in flight leaves no commit.
    """
    base = Path(get_plugin_dir(plugin_dir))
    if not branch_exists(branch, cwd=base):
        output_error("BRANCH_NOT_FOUND", f"Branch not found: {branch}", output)
        return
    try:
        supplied, policy_source = _supplied(file or [])
        ctx = PluginContext.load(base, rev=f"refs/heads/{branch}", policy_path=policy_source)
    except _FileError as e:
        output_error("INVALID_FILE", str(e), output)
        return
    except PluginError as e:
        output_error(e.code, e.message, output)
        return

    from clo.adapters.registry import load_adapter

    config = RunConfig(
        plugin_ctx=ctx,
        adapter=load_adapter(ctx.manifest, ctx.policy),
        branch=branch,
        instruction=instruction,
        experiment=experiment,
        supplied=supplied,
        json_output=(output == OutputFormat.json),
    )

    try:
        result = optimize(config)
    except DeclarationError as e:
        output_error(e.code, e.message, output, {"problems": e.problems})
        return
    except (
        EndpointError,
        OutputClaimError,
        DirtyCheckoutError,
        BranchInUseError,
        BranchMovedError,
        RunInProgressError,
    ) as e:
        output_error(e.code, e.message, output)
        return
    except KeyboardInterrupt:
        message = "Interrupted: the try in flight left no commit."
        if output == OutputFormat.json:
            from clo.models.cli import CLIError

            typer.echo(CLIError(code="interrupted", message=message).model_dump_json(), err=True)
        else:
            typer.echo(message, err=True)
        raise typer.Exit(code=130) from None
    if result.halt is not None:
        halt = result.halt
        if isinstance(halt, InfrastructureHalt):
            code, message, details = "infrastructure_halt", halt.message, None
        else:
            code = "conversation_halt"
            message = f"{halt.message} (halt kind: {halt.halt_kind})"
            details = {"halt_kind": halt.halt_kind}
        message = f"{message.rstrip('.')}. Fix the cause first."
        if output == OutputFormat.json:
            from clo.models.cli import CLIError

            err = CLIError(code=code, message=message, details=details)
            typer.echo(err.model_dump_json(), err=True)
        else:
            typer.echo(f"Error: {code}: {message}", err=True)
        raise typer.Exit(code=2)
    if result.completion_reason in (CompletionReason.abandoned, CompletionReason.missing_inputs):
        code = (
            "change_abandoned"
            if result.completion_reason is CompletionReason.abandoned
            else "missing_inputs"
        )
        text = result.stop_reason if output == OutputFormat.json else f"{code}: {result.stop_reason}"
        output_error(code, text, output)
        return
    output_result(result, output)
