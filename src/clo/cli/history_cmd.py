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
from clo.core.git_ops import get_experiment_log
from clo.core.plugin_context import NoBranchesError, find_latest_experiment_branch


@app.command()
def history(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """List all experiments on the latest run branch."""
    base = Path(get_plugin_dir(plugin_dir))

    try:
        branch = find_latest_experiment_branch(base)
    except NoBranchesError as e:
        output_error(e.code, e.message, output)
        return

    records = get_experiment_log(branch, cwd=base)

    if output == OutputFormat.json:
        output_result([r.model_dump() for r in records], output)
    else:
        if not records:
            typer.echo("No experiments found.")
            return
        for r in records:
            if r.outcome == "abandoned":
                detail = _format_abandoned_history_line(r.abandon_envelope, r.abandon_reason)
                typer.echo(f"[!] {r.experiment_id}: abandoned ({r.abandon_reason}) — {detail}")
                continue
            marker = "+" if r.outcome == "success" else "-"
            typer.echo(
                f"[{marker}] {r.experiment_id}: {r.hypothesis} ({r.primary_metric}: {r.primary_before} → {r.primary_after})"
            )


def _format_abandoned_history_line(envelope: object, reason: str) -> str:
    from clo.models.abandon_envelope import (
        ProposerCheckBurnoutPayload,
        RepairBurnoutPayload,
        RoleMalformedPayload,
    )

    if isinstance(envelope, ProposerCheckBurnoutPayload):
        n_objections = len(envelope.objections)
        return f"{envelope.proposer_attempts} attempts, {n_objections} objection(s)"
    if isinstance(envelope, RepairBurnoutPayload):
        return f"{envelope.repair_attempts} repairs: {envelope.final_failure.diagnosis[:60]}"
    if isinstance(envelope, RoleMalformedPayload):
        snippet = envelope.last_raw_output[:60].replace("\n", " ")
        return f"malformed output: {snippet}"
    return reason or "unknown"
