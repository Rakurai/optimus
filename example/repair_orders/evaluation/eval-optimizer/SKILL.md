---
name: eval-optimizer
description: Skill for consuming evaluation reports and directing targeted workflow improvements based on precision, recall, failure patterns, and per-field analysis.
---

# Eval Optimizer Skill

Consumes a structured evaluation report and produces actionable optimization
directives for the repair order extraction workflow.

## Overview

This skill teaches an optimizer agent how to read evaluation results, identify
the weakest parts of the extraction pipeline, and suggest targeted changes.
The evaluation report provides precision, recall, per-field breakdowns, and
concrete failure examples.

## Prerequisites

* A JSON evaluation report (see `EVAL_SUMMARY_CONTEXT.md` for schema)
* Access to workflow source files (executors, prompts, schema definitions)
* Ground truth dataset (`eval_dataset.jsonl`)

## Input

The optimizer receives a JSON report with this structure:

```json
{
  "precision": 0.40,
  "recall": 0.15,
  "details": { "true_positives": 204, "false_positives": 308, "false_negatives": 1162 },
  "failures": [
    { "field": "sections.0.lines.0.part_number", "predicted": null, "expected": "11-42-7-953-129" }
  ],
  "per_field": {
    "sections": { "precision": 0.35, "recall": 0.12, "details": { ... } }
  }
}
```

## Optimization Workflow

### Step 1: Triage by Metric

Read the top-level scores to determine the primary problem:

| Condition | Diagnosis | Priority |
|-----------|-----------|----------|
| Low precision, acceptable recall | Workflow hallucinating or extracting wrong values | Fix extraction accuracy |
| Low recall, acceptable precision | Workflow missing fields entirely | Expand extraction coverage |
| Both low | Fundamental extraction issue | Start with recall, then precision |

### Step 2: Identify Failure Clusters

Group the `failures` array by field prefix to find systematic issues.
Take the top 5 most common prefixes (first 3 segments of the dot-path).

Common cluster patterns:

| Pattern | Root Cause | Fix |
|---------|-----------|-----|
| Many `predicted: null` in same prefix | Section not being extracted | Add extraction logic for that section |
| Many wrong values in same prefix | Prompt extracting from wrong region | Fix prompt targeting |
| Scattered failures across all prefixes | General model quality issue | Improve base prompt or model |

### Step 3: Use Per-Field Breakdown

The `per_field` section (filtered by percentile) surfaces the weakest areas.
When the report is generated with `percentile=25, percentile_mode="bottom"`,
only the worst 25% of field prefixes appear in `per_field`.

For each weak field prefix, the optimizer should:

1. Locate the executor responsible for extracting that section
2. Examine the prompt or extraction logic
3. Compare failure examples against the PDF content
4. Propose a targeted fix

### Step 4: Generate Directives

Produce optimization directives in this format:

```json
{
  "directives": [
    {
      "priority": 1,
      "target": "executors.py::extract_line_items",
      "issue": "Line items not being extracted — 85% of FN are in sections.0.lines.*",
      "action": "Add explicit line-item extraction to the prompt with expected schema",
      "evidence": {
        "affected_fields": 42,
        "sample_failure": { "field": "sections.0.lines.0.part_number", "predicted": null, "expected": "11-42-7-953-129" }
      }
    },
    {
      "priority": 2,
      "target": "executors.py::extract_header",
      "issue": "Dealer name extracted with wrong casing/formatting",
      "action": "Normalize output or update ground truth to match actual document casing",
      "evidence": {
        "affected_fields": 6,
        "sample_failure": { "field": "sections.0.header.dealer_name", "predicted": "Bmw Of Manhattan", "expected": "BMW OF MANHATTAN" }
      }
    }
  ]
}
```

### Step 5: Validate After Changes

After applying directives, request a new evaluation report and compare scores:

* `delta_precision = new_precision - old_precision`
* `delta_recall = new_recall - old_recall`

If both deltas are non-negative and at least one is positive, the change is an
improvement. If either regresses, revert and try a different approach.

## Decision Tree

```text
START
  │
  ├─ recall < 0.5?
  │   ├─ YES → Check failures where predicted=null
  │   │         → Group by prefix → Find missing extractors
  │   │         → Add extraction logic for uncovered sections
  │   └─ NO → proceed
  │
  ├─ precision < 0.7?
  │   ├─ YES → Check failures where predicted != expected (both non-null)
  │   │         → Categorize: wrong value vs wrong field vs formatting
  │   │         → Fix prompts, add validation, normalize outputs
  │   └─ NO → proceed
  │
  ├─ per_field has outliers (score < 0.3)?
  │   ├─ YES → Target those specific executors/sections
  │   └─ NO → Overall quality acceptable
  │
  └─ DONE → Report directives
```

## File References

| File | Role |
|------|------|
| `EVAL_SUMMARY_CONTEXT.md` | Report schema documentation |
| `eval_dataset.jsonl` | Ground truth dataset |
| `../executors.py` | Workflow executors (optimization targets) |
| `../workflow.py` | Workflow graph definition |

## Constraints

* Do not modify ground truth unless the document itself confirms the GT is wrong
* Prefer targeted prompt changes over architectural rewrites
* Always request a new evaluation after changes to confirm improvement
* Track optimization history (before/after scores per directive)
