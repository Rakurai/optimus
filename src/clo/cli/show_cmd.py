from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from clo.cli.abandon_render import format_detail, format_score, measured_parent_text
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
from clo.core.git_ops import get_comparison_diff, get_experiment_log
from clo.core.plugin_context import PluginError, resolve_run_branch
from clo.models.experiment import ExperimentRecord


def _vector(values: dict[str, float]) -> str:
    return ", ".join(f"{name}={value:g}" for name, value in values.items())


def _comparison(record: ExperimentRecord, base: Path) -> tuple[list[str], str] | None:
    """Paths and patch against the recorded comparison commit, from Git alone.

    An abandonment made no candidate change; an unrecorded or unknown comparison gives ``None``.
    """
    if record.measured_parent is None:
        return None
    if record.outcome == "abandoned":
        return [], ""
    return get_comparison_diff(record.measured_parent, record.commit_sha, cwd=base)


@app.command()
def show(
    experiment_id: Annotated[str, typer.Argument(help="Experiment ID (e.g., exp-001)")],
    plugin_dir: PluginDirOption = "",
    run: Annotated[str | None, typer.Option(help="Run id to read (default: latest run)")] = None,
    output: OutputOption = OutputFormat.text,
) -> None:
    """Show one experiment's recorded facts and its changes against its comparison commit."""
    base = Path(get_plugin_dir(plugin_dir))

    try:
        branch = resolve_run_branch(base, run)
    except PluginError as e:
        output_error(e.code, e.message, output)
        return

    records = get_experiment_log(branch, cwd=base)
    match = [r for r in records if r.experiment_id == experiment_id]

    if not match:
        output_error("NOT_FOUND", f"Experiment '{experiment_id}' not found.", output)
        return

    record = match[0]
    available = evidence_available(record.evidence_ref, base)
    comparison = _comparison(record, base)

    if output == OutputFormat.json:
        data = record_json(record, available)
        if comparison is not None:
            data["changed_paths"], diff = comparison
            if diff:
                data["diff"] = diff
        output_result(data, output)
        return

    lines = [f"Experiment: {record.experiment_id}", f"Outcome: {record.outcome}"]
    if record.outcome == "abandoned":
        lines += [
            f"Stage: {record.abandon_stage or 'not recorded'}",
            f"Reason: {record.abandon_reason}",
        ]
    elif record.hypothesis:
        lines.append(f"Hypothesis: {record.hypothesis}")
    lines.append(f"Measured parent: {measured_parent_text(record, short=False)}")
    if record.outcome == "abandoned":
        lines.append(f"Detail: {format_detail(record)}")
    else:
        lines.append(
            f"Primary: {record.primary_metric} {format_score(record.primary_before)}"
            f" → {format_score(record.primary_after)}"
        )
        if record.metrics_before:
            lines.append(f"Metrics before: {_vector(record.metrics_before)}")
        if record.metrics_after:
            lines.append(f"Metrics after: {_vector(record.metrics_after)}")
        lines.append(f"Eligible: {'yes' if record.eligible else 'no'}")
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
    if record.lesson:
        lines.append(f"Lesson: {record.lesson}")
    if comparison is not None and comparison[0]:
        paths, diff = comparison
        lines += ["Changed paths:", *(f"  {p}" for p in paths)]
        lines += ["", f"Diff:\n{diff}"]
    typer.echo("\n".join(lines))
