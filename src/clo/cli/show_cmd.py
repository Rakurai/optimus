from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.abandon_render import format_detail, format_score
from clo.cli.app import (
    OutputFormat,
    OutputOption,
    PluginDirOption,
    app,
    get_plugin_dir,
    output_error,
    output_result,
)
from clo.cli.constraint_render import constraint_line
from clo.cli.evidence import evidence_available
from clo.cli.record_json import record_json
from clo.core.git_ops import get_card, get_commit_diff, resolve_commit


def _vector(values: dict[str, float]) -> str:
    return ", ".join(f"{name}={value:g}" for name, value in values.items())


@app.command()
def show(
    sha: Annotated[str, typer.Argument(help="Commit that recorded the card")],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show one card's recorded facts and its changes against its parent commit."""
    base = Path(get_plugin_dir(plugin_dir))

    full = resolve_commit(sha, cwd=base)
    record = get_card(full, cwd=base) if full else None
    if full is None or record is None:
        output_error("NOT_FOUND", f"No card recorded by '{sha}'.", output)
        return

    available = evidence_available(record.evidence_ref, base)
    diff = get_commit_diff(full, cwd=base)

    if output == OutputFormat.json:
        data = record_json(record, available)
        if diff:
            data["diff"] = diff
        output_result(data, output)
        return

    lines = [
        f"Commit: {full}",
        f"Experiment: {record.experiment_id}",
        f"Outcome: {record.outcome}",
    ]
    if record.outcome == "abandoned":
        lines += [
            f"Stage: {record.abandon_stage or 'not recorded'}",
            f"Reason: {record.abandon_reason}",
            f"Detail: {format_detail(record)}",
        ]
    else:
        lines.append(f"Primary: {record.primary_metric} {format_score(record.primary_after)}")
        if record.metrics_after:
            lines.append(f"Metrics: {_vector(record.metrics_after)}")
        lines.append(f"Eligible: {'yes' if record.eligible else 'no'}")
    if record.request:
        lines.append(f"Request: {record.request}")
    if record.hypothesis:
        lines.append(f"Hypothesis: {record.hypothesis}")
    if (constraints := constraint_line(record.constraints)) is not None:
        lines.append(constraints)
    if record.evidence_ref is not None:
        lines.append(
            f"Evidence: {record.evidence_ref} ({'available' if available else 'unavailable'})"
        )
    if record.check_retries is not None:
        lines.append(f"Check retries: {record.check_retries}")
    if record.repairs is not None:
        lines.append(f"Repairs: {record.repairs}")
    if record.abandon_cause:
        lines.append(f"Cause: {record.abandon_cause}")
    if record.lesson:
        lines.append(f"Lesson: {record.lesson}")
    if record.evaluator_feedback:
        lines.append(f"Feedback: {record.evaluator_feedback}")
    if diff:
        lines += ["", f"Diff:\n{diff}"]
    typer.echo("\n".join(lines))
