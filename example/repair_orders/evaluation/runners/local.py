"""Local evaluation runner.

Executes scorers in-process. No Azure dependencies required.
"""

import argparse
import json
import sys
from pathlib import Path

try:
    from ..scorers import SCORERS
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from scorers import SCORERS


def run_local(
    rows: list[dict],
    metrics: list[str] | None = None,
    fields: list[str] | None = None,
    workflow_name: str | None = None,
    percentile: float | None = None,
    percentile_mode: str = "bottom",
) -> dict:
    """Run scoring locally on eval rows and return a structured report.

    Args:
        rows: List of dicts with 'predicted' and 'ground_truth' (JSON strings).
        metrics: Which metrics to compute. Defaults to all available.
        fields: Optional list of field prefixes to filter (e.g. ["sections.0.header"]).
                Only keys matching these prefixes will be scored.
                When not specified, fields are auto-discovered from the data.
        workflow_name: Name/ID of the workflow (passed to the report).
        percentile: If set (0-100), filter per_field to this percentile slice.
        percentile_mode: "bottom" (default) to keep lowest percentile, "top" to keep highest.

    Returns:
        Structured report dict with precision, recall, details, failures, and per_field.
    """
    if metrics is None:
        metrics = list(SCORERS.keys())

    # Apply field filtering if specified
    if fields:
        filtered_rows = []
        for row in rows:
            pred = json.loads(row["predicted"])
            gt = json.loads(row["ground_truth"])
            pred = {k: v for k, v in pred.items() if any(k.startswith(f) for f in fields)}
            gt = {k: v for k, v in gt.items() if any(k.startswith(f) for f in fields)}
            filtered_rows.append({"predicted": json.dumps(pred), "ground_truth": json.dumps(gt)})
        rows = filtered_rows

    # Aggregate scoring
    aggregate = {}
    for metric_name in metrics:
        scorer = SCORERS.get(metric_name)
        if scorer is None:
            raise ValueError(f"Unknown metric: {metric_name}. Available: {list(SCORERS.keys())}")

        all_tp = 0
        all_fp = 0
        all_fn = 0
        all_errors = []

        for row in rows:
            result = scorer(row["predicted"], row["ground_truth"])
            all_tp += result["true_positives"]
            all_fp += result.get("false_positives", 0)
            all_fn += result.get("false_negatives", 0)
            all_errors.extend(result["errors"])

        denom = all_tp + all_fp if metric_name == "precision" else all_tp + all_fn
        score = all_tp / denom if denom > 0 else 0.0

        aggregate[metric_name] = {
            "score": score,
            "mode": "local",
            "true_positives": all_tp,
            "false_positives": all_fp,
            "false_negatives": all_fn,
            "errors": all_errors,
        }

    # Per-field breakdown
    # Auto-discover fields from the data if not specified
    if fields is None:
        discovered = set()
        for row in rows:
            gt = json.loads(row["ground_truth"])
            for k in gt:
                # Use the top-level key (first segment before '.')
                prefix = k.split(".")[0]
                discovered.add(prefix)
        fields = sorted(discovered)

    per_field = {}
    if fields:
        for field in fields:
            per_field[field] = {}
            for metric_name in metrics:
                scorer = SCORERS.get(metric_name)
                tp = 0
                fp = 0
                fn = 0
                for row in rows:
                    pred = json.loads(row["predicted"])
                    gt = json.loads(row["ground_truth"])
                    # Isolate just this field
                    pred_f = {k: v for k, v in pred.items() if k.startswith(field)}
                    gt_f = {k: v for k, v in gt.items() if k.startswith(field)}
                    result = scorer(json.dumps(pred_f), json.dumps(gt_f))
                    tp += result["true_positives"]
                    fp += result.get("false_positives", 0)
                    fn += result.get("false_negatives", 0)

                denom = tp + fp if metric_name == "precision" else tp + fn
                score = tp / denom if denom > 0 else 0.0
                per_field[field][metric_name] = {
                    "score": score,
                    "true_positives": tp,
                    "false_positives": fp,
                    "false_negatives": fn,
                }

    try:
        from ..harness import build_results_report
    except ImportError:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
        from evaluation.harness import build_results_report

    return build_results_report(
        aggregate,
        num_rows=len(rows),
        workflow_name=workflow_name,
        per_field=per_field,
        percentile=percentile,
        percentile_mode=percentile_mode,
    )


if __name__ == "__main__":
    
    parser = argparse.ArgumentParser(description="Run local evaluation on a JSONL dataset.")
    
    parser.add_argument(
        "--dataset_path", type=str, required=True, help="Path to JSONL file with 'predicted' and 'ground_truth' fields."
    )
    args = parser.parse_args()
    dataset_path = args.dataset_path

    with open(dataset_path) as f:
        sample_rows = [json.loads(line) for line in f if line.strip()]

    report = run_local(sample_rows, metrics=["precision", "recall"])
    print(json.dumps(report, indent=2))