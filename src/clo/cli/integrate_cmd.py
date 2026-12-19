from __future__ import annotations

from pathlib import Path
from typing import Annotated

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
from clo.core.git_ops import BranchInUseError, BranchMovedError, DirtyCheckoutError, GitError
from clo.core.integrate import IntegrateError, integrate
from clo.core.project_lock import RunInProgressError


@app.command(name="integrate")
def integrate_cmd(
    branch: Annotated[str, typer.Option("--branch", help="Finished branch to squash and delete")],
    into: Annotated[str, typer.Option("--into", help="Branch that receives the one commit")],
    message: Annotated[str, typer.Option("--message", help="What the result does, for the record")],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Squash an approved branch into another as one commit, then delete the branch.

    The commit has the target's tip as its only parent and the branch tip's tree, and carries the
    record of the branch's latest result so `clo history` and `clo show` read it as a card. A
    refusal exits 1 and changes nothing.
    """
    try:
        done = integrate(Path(get_plugin_dir(plugin_dir)), branch, into, message)
    except (
        IntegrateError,
        DirtyCheckoutError,
        BranchInUseError,
        BranchMovedError,
        RunInProgressError,
    ) as e:
        output_error(e.code, e.message, output)
        return
    except GitError as e:
        output_error("GIT_FAILED", str(e), output)
        return
    if output == OutputFormat.json:
        output_result(
            {
                "commit_sha": done.commit_sha,
                "into": done.into,
                "deleted_branch": done.deleted_branch,
                "output_subpath": done.output_subpath,
            },
            output,
        )
    else:
        typer.echo(f"Integrated {done.deleted_branch} into {done.into} at {done.commit_sha}")
