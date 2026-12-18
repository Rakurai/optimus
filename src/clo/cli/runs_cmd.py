from __future__ import annotations

from pathlib import Path
from typing import Any

import typer

from clo.cli.app import (
    OutputFormat,
    OutputOption,
    PluginDirOption,
    app,
    get_plugin_dir,
    output_result,
)
from clo.cli.constraint_render import constraints_suffix
from clo.cli.evidence import evidence_available
from clo.core.experiment_history import derive_baseline, derive_experiment_log
from clo.core.git_ops import get_raw_experiment_commits
from clo.core.plugin_context import list_run_refs


def _run_summary(run_id: str, ref: str, base: Path) -> dict[str, Any]:
    """One run's recorded facts. ``baseline`` is ``None`` when the branch records none."""
    raw = get_raw_experiment_commits(ref, cwd=base)
    log = derive_experiment_log(raw)
    found = derive_baseline(raw)
    baseline = None
    if found is not None:
        available = evidence_available(found.evidence_ref, base)
        baseline = {**found.model_dump(), "evidence_available": available}
    return {
        "run_id": run_id,
        "ref": ref,
        "measured": sum(r.outcome == "measured" for r in log),
        "abandoned": sum(r.outcome == "abandoned" for r in log),
        "baseline": baseline,
    }


def _vector(metrics: dict[str, float]) -> str:
    return ", ".join(f"{name}={value}" for name, value in metrics.items())


def _text_line(run: dict[str, Any]) -> str:
    head = f"{run['run_id']} ({run['ref']}): {run['measured']} measured, {run['abandoned']} abandoned"
    baseline = run["baseline"]
    if baseline is None:
        return f"{head}; no baseline record"
    score = "score not recorded" if baseline["primary_score"] is None else baseline["primary_score"]
    eligible = "eligible" if baseline["eligible"] else "ineligible"
    evidence = "available" if baseline["evidence_available"] else "unavailable"
    return (
        f"{head}; baseline {baseline['commit_sha']} {baseline['primary_metric']}={score} "
        f"[{_vector(baseline['metrics'])}]{constraints_suffix(baseline['constraints'])} "
        f"{eligible}, evidence {evidence}"
    )


@app.command()
def runs(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """List runs from local and remote-tracking branches with each run's recorded baseline."""
    base = Path(get_plugin_dir(plugin_dir))
    listed = [_run_summary(run_id, ref, base) for run_id, ref in list_run_refs(base).items()]

    if output == OutputFormat.json:
        output_result(listed, output)
    elif not listed:
        typer.echo("No runs found.")
    else:
        for run in listed:
            typer.echo(_text_line(run))
