from __future__ import annotations

import contextlib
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
from clo.core.git_ops import GitError, get_commit_diff, get_experiment_log
from clo.core.plugin_context import NoBranchesError, find_latest_experiment_branch
from clo.models.abandon_envelope import (
    ProposerCheckBurnoutPayload,
    RepairBurnoutPayload,
    RoleMalformedPayload,
)


@app.command()
def show(
    experiment_id: Annotated[str, typer.Argument(help="Experiment ID (e.g., exp-001)")],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show one experiment's full details + diff."""
    base = Path(get_plugin_dir(plugin_dir))

    try:
        branch = find_latest_experiment_branch(base)
    except NoBranchesError as e:
        output_error(e.code, e.message, output)
        return

    records = get_experiment_log(branch, cwd=base)
    match = [r for r in records if r.experiment_id == experiment_id]

    if not match:
        output_error("NOT_FOUND", f"Experiment '{experiment_id}' not found.", output)
        return

    record = match[0]
    diff = ""
    if record.commit_sha:
        with contextlib.suppress(GitError):
            diff = get_commit_diff(record.commit_sha, cwd=base)

    if output == OutputFormat.json:
        data = record.model_dump()
        data["diff"] = diff
        output_result(data, output)
    else:
        typer.echo(f"Experiment: {record.experiment_id}")
        typer.echo(f"Outcome: {record.outcome}")
        if record.outcome == "abandoned":
            typer.echo(f"Abandoned: {record.abandon_reason}")
            _render_abandon_envelope(record.abandon_envelope)
        else:
            typer.echo(f"Hypothesis: {record.hypothesis}")
            typer.echo(f"Change: {record.change_description}")
            typer.echo(
                f"Primary: {record.primary_metric} {record.primary_before} → {record.primary_after}"
            )
            typer.echo(f"Lesson: {record.lesson}")
        if diff:
            typer.echo(f"\nDiff:\n{diff}")


def _render_abandon_envelope(envelope: object) -> None:
    """Render the discriminated-union payload for ``clo show`` text mode."""
    if envelope is None:
        typer.echo("(no structured payload — pre-cutover prose-only commit)")
        return
    if isinstance(envelope, ProposerCheckBurnoutPayload):
        typer.echo(f"Proposer attempts: {envelope.proposer_attempts}")
        if envelope.objections:
            typer.echo("Objections (severity-grouped):")
            for sev in ("high", "medium", "low"):
                grouped = [o for o in envelope.objections if o.severity == sev]
                if grouped:
                    typer.echo(f"  {sev}:")
                    for o in grouped:
                        typer.echo(f"    - {o.message}")
        if envelope.llm_prose:
            typer.echo(f"\nLLM feedback:\n{envelope.llm_prose}")
        return
    if isinstance(envelope, RepairBurnoutPayload):
        typer.echo(f"Repair attempts: {envelope.repair_attempts}")
        typer.echo(f"Final diagnosis: {envelope.final_failure.diagnosis}")
        if envelope.final_failure.repair_direction:
            typer.echo(f"Last repair direction: {envelope.final_failure.repair_direction}")
        return
    if isinstance(envelope, RoleMalformedPayload):
        max_chars = 500
        truncated = envelope.last_raw_output[:max_chars]
        if len(envelope.last_raw_output) > max_chars:
            truncated += "…"
        typer.echo(f"Retry count: {envelope.retry_count}")
        typer.echo(f"Last raw output:\n{truncated}")
        return
