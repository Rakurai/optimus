"""Evaluation harness — unified entry point for local and Foundry evaluation.

Usage:
    from evaluation import evaluate

    result = evaluate(
        predicted={"sections": [...]},
        ground_truth={"sections": [...]},
        metrics=["precision", "recall"],
        fields=["sections.0.header"],
    )
"""

import json
from datetime import datetime, timezone
from pathlib import Path

from .flatten import filter_fields, flatten_json, prepare_row
from .scorers import SCORERS


def evaluate(
    predicted: dict | None = None,
    ground_truth: dict | str | None = None,
    dataset_path: str | None = None,
    rows: list[dict] | None = None,
    metrics: list[str] | None = None,
    fields: list[str] | None = None,
    output_path: str | None = None,
    workflow_name: str | None = None,
    percentile: float | None = None,
    percentile_mode: str = "bottom",
) -> dict:
    """Run evaluation and return a structured report.

    Supports three input modes:
        1. In-memory: provide predicted + ground_truth dicts directly.
        2. Dataset: provide dataset_path pointing to a JSONL file.
        3. Pre-built rows: provide rows directly (list of dicts with 'predicted' and 'ground_truth').

    Args:
        predicted: Extracted JSON dict from the workflow (nested).
        ground_truth: Ground truth dict or path to a JSON file.
        dataset_path: Path to a JSONL file with pre-flattened rows.
        rows: Pre-built eval rows (list of dicts with 'predicted'/'ground_truth' JSON strings).
        metrics: List of metric names to compute. Defaults to all.
        fields: Optional field prefixes to filter evaluation scope.
        output_path: If provided, write structured JSON result to this file.
        workflow_name: Name/ID of the workflow that produced the predictions.
        percentile: If set (0-100), filter per_field to this percentile slice.
        percentile_mode: "bottom" (default) to keep lowest percentile, "top" to keep highest.

    Returns:
        Structured report dict with precision, recall, details, failures, and per_field.
    """
    # Build eval rows if not provided directly
    if rows is None:
        rows = _build_rows(predicted, ground_truth, dataset_path, fields)

    if not rows:
        raise ValueError("No evaluation rows. Provide predicted+ground_truth or dataset_path.")

    from .runners.local import run_local

    report = run_local(
        rows,
        metrics=metrics,
        fields=fields,
        workflow_name=workflow_name,
        percentile=percentile,
        percentile_mode=percentile_mode,
    )

    if output_path:
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w") as f:
            json.dump(report, f, indent=2, default=str)

    return report


def _build_rows(
    predicted: dict | None,
    ground_truth: dict | str | None,
    dataset_path: str | None,
    fields: list[str] | None,
) -> list[dict]:
    """Build eval rows from either in-memory inputs or a dataset file."""
    if dataset_path:
        return _load_dataset(dataset_path)

    if predicted is None or ground_truth is None:
        return []

    # Load ground truth from file if path
    if isinstance(ground_truth, str):
        with open(ground_truth) as f:
            ground_truth = json.load(f)

    return [prepare_row(predicted, ground_truth, fields)]


def _load_dataset(path: str) -> list[dict]:
    """Load JSONL dataset file."""
    rows = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def build_results_report(
    results: dict,
    num_rows: int | None = None,
    workflow_name: str | None = None,
    per_field: dict | None = None,
    percentile: float | None = None,
    percentile_mode: str = "bottom",
) -> dict:
    """Build a JSON-serializable evaluation report.

    Args:
        results: Dict mapping metric name to result dict (as returned by run_local aggregate).
        num_rows: Number of rows evaluated.
        workflow_name: Name/ID of the workflow that produced the predictions.
        per_field: Optional per-field breakdown dict from run_local.
        percentile: If set (0-100), filter per_field to only include fields in this percentile
            slice based on average score. E.g. percentile=25 with mode "bottom" returns the
            lowest-scoring 25% of fields; with mode "top" returns the highest-scoring 25%.
        percentile_mode: "bottom" (default) to keep lowest percentile, "top" to keep highest.

    Returns:
        Structured dict suitable for passing to another system or serializing to JSON.
    """
    import subprocess

    try:
        git_hash = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], text=True
        ).strip()
    except Exception:
        git_hash = "unknown"

    try:
        branch = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"], text=True
        ).strip()
    except Exception:
        branch = "unknown"

    timestamp = datetime.now(timezone.utc).isoformat()

    if workflow_name is None:
        try:
            from ..workflow import build_repair_order_workflow
            wf = build_repair_order_workflow()
            workflow_name = getattr(wf, "name", None) or type(wf).__name__
        except Exception:
            workflow_name = "repair_order_workflow"

    # Aggregate details across all metrics
    total_tp = sum(data.get("true_positives", 0) for data in results.values())
    total_fp = sum(data.get("false_positives", 0) for data in results.values())
    total_fn = sum(data.get("false_negatives", 0) for data in results.values())

    # Collect unique failures (predicted vs expected pairs)
    seen = set()
    failures = []
    for data in results.values():
        for err in data.get("errors", []):
            key = (err.get("field"), err.get("predicted"), err.get("expected"))
            if key not in seen:
                seen.add(key)
                failures.append({
                    "field": err.get("field"),
                    "predicted": err.get("predicted"),
                    "expected": err.get("expected"),
                })

    report = {
        "workflow": workflow_name,
        "branch": branch,
        "git_hash": git_hash,
        "timestamp": timestamp,
        "num_rows": num_rows,
        "precision": results["precision"]["score"] if "precision" in results else None,
        "recall": results["recall"]["score"] if "recall" in results else None,
        "details": {
            "true_positives": total_tp,
            "false_positives": total_fp,
            "false_negatives": total_fn,
        },
        "failures": failures,
    }

    if per_field:
        built_per_field = {
            field: {
                "precision": field_metrics["precision"]["score"] if "precision" in field_metrics else None,
                "recall": field_metrics["recall"]["score"] if "recall" in field_metrics else None,
                "details": {
                    "true_positives": sum(m.get("true_positives", 0) for m in field_metrics.values()),
                    "false_positives": sum(m.get("false_positives", 0) for m in field_metrics.values()),
                    "false_negatives": sum(m.get("false_negatives", 0) for m in field_metrics.values()),
                },
            }
            for field, field_metrics in per_field.items()
        }

        if percentile is not None and built_per_field:
            import math

            def _avg_score(entry):
                scores = [v for v in [entry.get("precision"), entry.get("recall")] if v is not None]
                return sum(scores) / len(scores) if scores else 0.0

            sorted_fields = sorted(built_per_field.items(), key=lambda x: _avg_score(x[1]))
            n = len(sorted_fields)
            cutoff = max(1, math.ceil(n * percentile / 100))

            if percentile_mode == "top":
                filtered = sorted_fields[n - cutoff:]
            else:
                filtered = sorted_fields[:cutoff]

            built_per_field = dict(filtered)

        report["per_field"] = built_per_field

    return report


def print_results(results: dict, num_rows: int | None = None, workflow_name: str | None = None) -> None:
    """Print evaluation results as a formatted table with git hash, timestamp, and workflow info.

    Args:
        results: Dict mapping metric name to result dict (as returned by run_local).
        num_rows: Number of rows evaluated (optional, for display).
        workflow_name: Name/ID of the workflow that produced the predictions.
    """
    report = build_results_report(results, num_rows, workflow_name)

    print(f"\n{'=' * 60}")
    print(f"  Evaluation Results")
    print(f"{'=' * 60}")
    print(f"  Workflow:    {report['workflow']}")
    print(f"  Branch:     {report['branch']}")
    print(f"  Git Hash:   {report['git_hash']}")
    print(f"  Timestamp:  {report['timestamp']}")
    if num_rows is not None:
        print(f"  Rows:       {num_rows}")
    print(f"{'=' * 60}")
    print(f"  {'Metric':<12} {'Score':>8}")
    print(f"  {'-'*12} {'-'*8}")
    if report.get("precision") is not None:
        print(f"  {'precision':<12} {report['precision']:.1%}")
    if report.get("recall") is not None:
        print(f"  {'recall':<12} {report['recall']:.1%}")
    print(f"{'=' * 60}")
    print(f"  Details:")
    details = report.get("details", {})
    print(f"    True Positives:   {details.get('true_positives', '-')}")
    print(f"    False Positives:  {details.get('false_positives', '-')}")
    print(f"    False Negatives:  {details.get('false_negatives', '-')}")
    print(f"{'=' * 60}\n")
