---
title: Evaluation Summary Context
description: Schema and semantics of the evaluation report output, used as context for an optimizer agent that directs workflow improvements.
---

## Purpose

This document describes the JSON report produced by `run_local()`. An optimizer
agent consumes this report to identify what in the workflow needs to change.

## Report Schema

```json
{
  "workflow": "string — name of the workflow that produced predictions",
  "branch": "string — git branch at evaluation time",
  "git_hash": "string — short commit hash",
  "timestamp": "string — ISO 8601 UTC timestamp",
  "num_rows": "int — number of documents evaluated",
  "precision": "float (0-1) — TP / (TP + FP), how many predicted fields are correct",
  "recall": "float (0-1) — TP / (TP + FN), how many ground truth fields were found",
  "details": {
    "true_positives": "int — fields predicted correctly",
    "false_positives": "int — fields predicted but wrong or not in ground truth",
    "false_negatives": "int — ground truth fields missed entirely"
  },
  "failures": [
    {
      "field": "string — dot-notation path to the field (e.g. sections.0.header.dealer_name)",
      "predicted": "string | null — what the workflow extracted (null = missing)",
      "expected": "string | null — what ground truth says it should be (null = field shouldn't exist)"
    }
  ],
  "per_field": {
    "<field_prefix>": {
      "precision": "float — precision scoped to this field prefix",
      "recall": "float — recall scoped to this field prefix",
      "details": {
        "true_positives": "int",
        "false_positives": "int",
        "false_negatives": "int"
      }
    }
  }
}
```

## Field Definitions

| Field | Meaning |
|-------|---------|
| `precision` | Of everything the workflow predicted, what fraction is correct. Low precision means the workflow is hallucinating or extracting wrong values. |
| `recall` | Of everything in ground truth, what fraction the workflow found. Low recall means the workflow is missing fields. |
| `true_positives` | Fields where predicted value matches ground truth exactly (case-insensitive). |
| `false_positives` | Fields the workflow predicted but got wrong — either wrong value or key not in ground truth. |
| `false_negatives` | Fields present in ground truth that the workflow failed to extract. |
| `failures` | Concrete examples of discrepancies — the predicted/expected pairs that failed. |
| `per_field` | Breakdown by field prefix. Filtered by percentile when requested. |

## How to Interpret for Optimization

### Low Precision (high FP)

The workflow is extracting fields incorrectly. Look at `failures` where `predicted`
is non-null but differs from `expected`. Common causes:

- OCR/extraction errors in specific regions
- Schema mismatch (extracting from wrong section)
- Hallucinated values from the LLM

**Action:** Improve extraction prompts, add validation, or constrain output schema.

### Low Recall (high FN)

The workflow is missing fields. Look at `failures` where `predicted` is `null`.
Common causes:

- Fields not addressed in the extraction prompt
- Document layout variation not handled
- Nested structures being flattened incorrectly

**Action:** Expand extraction coverage, handle layout variants, fix flattening logic.

### Per-Field Analysis

Use `per_field` to identify which structural sections are weakest. The percentile
filter (e.g. `percentile=25, percentile_mode="bottom"`) surfaces the worst 25% of
field prefixes. Focus optimization effort on these areas first.

### Failure Patterns

Group `failures` by field path prefix to find systematic issues:

- Many failures in `sections.0.lines.*` → line-item extraction is broken
- Failures in `sections.0.header.*` → header parsing needs work
- `predicted: null` across many fields → entire section not being extracted

## Usage

```python
from src.graph_workflows.repair_orders.evaluation.runners.local import run_local

report = run_local(
    rows,
    metrics=["precision", "recall"],
    percentile=25,
    percentile_mode="bottom",
)
# report is the JSON dict described above
```

## Optimizer Integration

Feed this report as structured context to an optimizer agent. The agent should:

1. Read `precision` and `recall` to assess overall quality
2. Examine `failures` for concrete error patterns
3. Use `per_field` to prioritize which parts of the workflow to fix first
4. Suggest targeted changes to executors, prompts, or schema definitions
