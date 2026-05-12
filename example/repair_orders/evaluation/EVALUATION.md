# Evaluation Harness

Measures extraction quality for the repair order workflow. One function, multiple execution modes, same scoring logic everywhere.

## Quick Start

```python
from src.graph_workflows.repair_orders.evaluation import evaluate

# In-memory (local, no Azure creds needed)
result = evaluate(
    predicted={"sections": [...]},
    ground_truth={"sections": [...]},
    metrics=["accuracy", "precision", "recall"],
    mode="local",
    fields=["sections.0.header"],
)

# From dataset file
result = evaluate(dataset_path="eval_dataset.jsonl", mode="local")

# Per-metric routing
result = evaluate(
    predicted=pred,
    ground_truth=gt,
    mode={"accuracy": "local", "recall": "foundry"},
)

# Save structured output
result = evaluate(..., output_path="results/run_001.json")
```

## End-to-End Process

```
┌─────────────┐     ┌──────────────┐     ┌───────────────┐     ┌──────────────────┐
│  run.py     │ ──► │ eval_dataset │ ──► │  evaluate()   │ ──► │ Structured JSON   │
│ (workflow)  │     │   .jsonl     │     │  (harness)    │     │ (scores + errors) │
└─────────────┘     └──────────────┘     └───────────────┘     └──────────────────┘
```

### Step 1: Run the Workflow

`run.py` processes a PDF and, when given a ground truth path, produces the evaluation dataset.

```python
from graph_workflows.repair_orders.run import run

result = await run(
    pdf_path="data/repair-orders/201414.pdf",
    eval_gt_path="data/repair-orders/201414.json",
    eval_fields=["sections.0.header", "sections.0.content.job"],
)
```

What happens:

1. Workflow runs: PDF → images → OCR → LLM extraction → JSON result
2. Both the workflow result and ground truth are **flattened** into dot-notation key-value dicts
3. If `eval_fields` is specified, only keys matching those prefixes are kept
4. A JSONL row is appended to `evaluation/eval_dataset.jsonl`

### Step 2: Run Evaluation

```python
from src.graph_workflows.repair_orders.evaluation import evaluate

# Local (fast, no Azure needed)
results = evaluate(dataset_path="evaluation/eval_dataset.jsonl", mode="local")

# Foundry (auditable, portal dashboards)
results = evaluate(dataset_path="evaluation/eval_dataset.jsonl", mode="foundry")
```

## Two Execution Modes

| Mode | Description | When to use |
|------|-------------|-------------|
| `local` | Runs scoring in-process, pure Python | Fast iteration, CI/CD, no Azure dependency |
| `foundry` | Submits to Azure AI Foundry evaluators | Auditable runs, portal dashboards, team visibility |

Each metric can independently choose its execution mode:

```python
mode = "local"                                          # all metrics run locally
mode = "foundry"                                        # all metrics run on Foundry
mode = {"accuracy": "local", "recall": "foundry"}       # per-metric routing
```

## Two Data Input Modes

### In-Memory

Pass predicted and ground truth dicts directly:

```python
results = evaluate(
    predicted={"sections": [{"header": {"customer_name": "Scott"}}]},
    ground_truth={"sections": [{"header": {"customer_name": "Scott"}}]},
    metrics=["accuracy"],
    mode="local",
)
```

### From JSONL Dataset

Point to a pre-built dataset file:

```python
results = evaluate(
    dataset_path="evaluation/eval_dataset.jsonl",
    metrics=["accuracy", "precision", "recall"],
    mode="foundry",
)
```

The harness detects which input mode based on what's provided:

- `predicted` + `ground_truth` → in-memory mode
- `dataset_path` → file mode

## Field Filtering

Scope evaluation to specific parts of the document:

```python
results = evaluate(
    predicted=pred,
    ground_truth=gt,
    fields=["sections.0.header.customer_name", "sections.0.header.vin"],
    mode="local",
)
```

| Filter | What it evaluates |
|--------|-------------------|
| `["sections.0.header"]` | Only header fields (customer name, VIN, dates) |
| `["sections.0.content.job"]` | Only job line items |
| `["sections.0.content.labor"]` | Only labor entries |
| `["doc_id"]` | Just the document ID |
| `None` (default) | All fields |

## Flattening

Nested JSON is converted to dot-notation key-value dicts before scoring:

```json
// Input
{
  "sections": [{
    "header": {"customer_name": "Scott Pierce", "vin": "ABC123"}
  }]
}

// Flattened
{
  "sections.0.header.customer_name": "Scott Pierce",
  "sections.0.header.vin": "ABC123"
}
```

Dataset row format (JSONL):

```json
{"predicted": "{\"sections.0.header.customer_name\": \"Scott Pierce\", ...}", "ground_truth": "{\"sections.0.header.customer_name\": \"Scott Pierce\", ...}"}
```

## Scoring Logic

Compares flattened dicts field by field (case-insensitive):

- **Accuracy** = matching fields / (all unique keys across both dicts)
- **Precision** = matching fields / (total keys in predicted)
- **Recall** = matching fields / (total keys in ground truth)

A field "matches" when both dicts have the same key and `predicted[key].lower() == gt[key].lower()`.

## Output Structure

Consistent format regardless of execution mode:

```json
{
  "run_id": "6280754a-a985-4ca8-976c-58ec3fcfb473",
  "timestamp": "2026-05-06T21:51:10.763735+00:00",
  "mode": "local",
  "input": {
    "num_rows": 1,
    "fields_filter": ["sections.0.header"],
    "metrics_requested": ["accuracy", "precision", "recall"]
  },
  "results": {
    "accuracy": {
      "score": 0.5,
      "mode": "local",
      "correct_fields": 1,
      "total_fields": 2,
      "errors": [
        {
          "field": "sections.0.header.vin",
          "predicted": "suxcn205345423611",
          "expected": "5UXCW2C53K5423511"
        }
      ]
    },
    "precision": {
      "score": 0.5,
      "mode": "local",
      "correct_fields": 1,
      "total_fields": 2,
      "errors": [...]
    },
    "recall": {
      "score": 0.5,
      "mode": "local",
      "correct_fields": 1,
      "total_fields": 2,
      "errors": [...]
    }
  }
}
```

Foundry mode adds platform metadata:

```json
{
  "results": { ... },
  "_foundry": {
    "eval_id": "eval_84c9c0c2...",
    "run_id": "evalrun_abc123...",
    "status": "completed",
    "report_url": "https://ai.azure.com/..."
  }
}
```

## File Structure

```
evaluation/
├── __init__.py             # exports evaluate()
├── harness.py              # evaluate() entry point, orchestrates everything
├── scorers.py              # accuracy(), precision(), recall() — pure stdlib functions
├── flatten.py              # flatten_json(), filter_fields(), prepare_row()
├── runners/
│   ├── __init__.py
│   ├── local.py            # executes scorers in-process
│   └── foundry.py          # publishes + runs scorers on Azure AI Foundry
├── eval_dataset.jsonl      # generated dataset (gitignored)
└── EVALUATION.md           # this document
```

## Architecture

```
evaluate()                          ← single entry point
    │
    ├── flatten + filter            ← preprocessing (shared)
    │
    ├── mode == "local"
    │   └── runners/local.py
    │       └── scorers.py          ← actual scoring logic
    │
    └── mode == "foundry"
        └── runners/foundry.py
            ├── publish (if needed) ← registers scorers.py source on Foundry
            └── run                 ← submits dataset, polls for results
```

## Constraints

- Scoring logic in `scorers.py` must be stdlib-only (no external deps) so it can be serialized to Foundry
- `evaluate()` must work without Azure credentials when `mode="local"`
- Dataset JSONL rows contain pre-flattened dicts as JSON strings
- Field filtering happens before scoring, not inside scorers

## Input/Output Summary

| Input | Mode | Output |
|-------|------|--------|
| In-memory dicts | local | JSON with scores + field-level errors |
| In-memory dicts | foundry | Writes temp JSONL, submits to Foundry, returns scores |
| JSONL dataset | local | JSON with scores + field-level errors |
| JSONL dataset | foundry | Submits to Foundry, returns scores + run reference |
