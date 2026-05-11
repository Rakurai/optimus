# Experiment History MCP Server

> **Note:** This is the full future vision for the MCP server. v1 implements only 4 read-only tools that wrap CLI subcommands — see [PRD.md §10](PRD.md#10-experiment-history-mcp-server-v1) for the v1 scope. The data model described here (per-run directories, search index, experiment graph files) reflects the post-v1 architecture. v1 derives all state from git commit history and `clo/` files.

## Purpose

The Experiment History MCP Server provides intelligent retrieval over Git-backed experiment lineage for the Closed-Loop Plugin Optimizer. External agents access experiment history through this server rather than parsing Git logs directly.

This ensures consistent retrieval, context budgeting, staleness detection, and prevents agents from needing the entire Git history in context.

---

## Data Sources

The MCP server indexes and serves data from:

* Git commit history in the `clo/experiments/` namespace.
* Structured commit messages (hypothesis, result, lesson, refs).
* `.clo/runs/<run-id>/experiment_graph.json`
* `.clo/runs/<run-id>/candidates/<id>/evaluation.json`
* `.clo/runs/<run-id>/candidates/<id>/failure_report.json`
* `.clo/runs/<run-id>/candidates/<id>/promotion_decision.json`
* `.clo/runs/<run-id>/candidates/<id>/summary.md`
* `.clo/memory/lessons.md`
* `.clo/memory/failed_directions.md`
* `.clo/memory/successful_patterns.md`
* `.clo/memory/search_index.json`

---

## Tools

### `get_experiment_graph`

Returns the current experiment branch tree structure for a run.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `run_id` | string | yes | The run to query |
| `include_metrics` | boolean | no | Include summary metrics per node (default: true) |
| `include_status` | boolean | no | Include promotion status per node (default: true) |

**Returns:** Experiment graph with branches, commits, parent relationships, metrics summaries, and promotion status.

---

### `get_experiment_details`

Returns full details for a specific experiment.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `experiment_id` | string | yes | The experiment ID (e.g., `exp-0018`) |
| `include_patch` | boolean | no | Include the full patch content (default: false) |
| `include_evaluation` | boolean | no | Include full evaluation results (default: true) |
| `include_failure_report` | boolean | no | Include failure report (default: true) |

**Returns:** Experiment metadata including hypothesis, change description, metrics, decision, lesson, and optionally the full patch and evaluation data.

---

### `search_experiments`

Search experiments by similarity to a query. Uses the search index built from commit messages, evaluation results, and failure reports.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `query` | string | yes | Natural language query describing what to find |
| `run_id` | string | no | Scope to a specific run (default: all runs) |
| `filters` | object | no | Filter criteria (see below) |
| `max_results` | integer | no | Maximum results to return (default: 10) |

**Filter criteria:**

```json
{
  "status": ["promoted", "rejected", "failed"],
  "artifact_kinds": ["prompt", "executor", "tool_binding", "json_config"],
  "metric_name": "field_f1",
  "metric_min": 0.8,
  "metric_max": 1.0,
  "branch": "clo/experiments/invoice/run-001/table-recall-prompt"
}
```

**Returns:** Ranked list of matching experiments with summaries and relevance scores.

---

### `get_active_branches`

Returns all active experiment branches and their current status.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `run_id` | string | yes | The run to query |

**Returns:** List of active branches with their depth, experiment count, latest metrics, and current best experiment.

---

### `get_best_experiments`

Returns the top N experiments by a specified metric.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `run_id` | string | yes | The run to query |
| `metric` | string | yes | Metric name to rank by |
| `direction` | string | no | `maximize` or `minimize` (default: from policy) |
| `limit` | integer | no | Number of results (default: 5) |

**Returns:** Ranked list of experiments with their metrics, branch, and summary.

---

### `get_failed_directions`

Returns documented failed directions with reasons and lessons.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `run_id` | string | no | Scope to a specific run (default: all) |
| `query` | string | no | Filter by relevance to a query |

**Returns:** List of failed directions with description, experiments involved, failure reason, and lesson learned.

---

### `get_successful_patterns`

Returns documented successful patterns.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `run_id` | string | no | Scope to a specific run (default: all) |
| `query` | string | no | Filter by relevance to a query |

**Returns:** List of successful patterns with description, experiments involved, metric impact, and applicability notes.

---

### `get_lessons`

Returns the current lessons learned document.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `run_id` | string | no | Scope to a specific run (default: all) |

**Returns:** Structured lessons content.

---

### `get_branch_summary`

Returns a compact summary of a branch's experiment history.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `branch` | string | yes | Branch ref (e.g., `clo/experiments/invoice/run-001/table-recall-prompt`) |
| `detail_level` | string | no | `compact`, `standard`, or `full` (default: `standard`) |

**Returns:** Branch summary including direction explored, experiments tried, metric trajectory, best result, and whether the branch is still promising.

---

### `get_current_state`

Returns the current run state and objective context for experiment planning.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `run_id` | string | yes | The run to query |

**Returns:** Current objective, policy constraints, best metrics, active branches, total experiments, budget remaining, and stop condition proximity.

---

### `check_staleness`

Checks whether cached evaluation results may be stale due to evaluator or dataset changes.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `experiment_id` | string | yes | The experiment to check |

**Returns:** Staleness assessment with reason (evaluator changed, dataset changed, none) and recommendation (re-evaluate, trust, warn).

---

### `get_planner_context`

Composite tool that assembles the context package the experiment planner needs. Respects the optimizer's context budget.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `run_id` | string | yes | The run to query |
| `max_tokens` | integer | no | Context budget (default: from policy `max_context_tokens`) |
| `focus_query` | string | no | Optional focus area to prioritize relevant experiments |

**Returns:** Assembled context including:

* Current objective and policy summary.
* Current best metrics.
* Active branches (summarized).
* Top successful experiments (summarized).
* Top failed directions (summarized).
* Relevant prior attempts (if focus_query provided).
* Lessons learned.
* Budget and stop condition status.

Content is truncated/prioritized to fit within `max_tokens`.

---

### `record_experiment`

Records a completed experiment's metadata and updates the search index and memory documents.

**Parameters:**

| Name | Type | Required | Description |
|------|------|----------|-------------|
| `run_id` | string | yes | The run ID |
| `experiment_id` | string | yes | The experiment ID |
| `hypothesis` | string | yes | The hypothesis tested |
| `change_description` | string | yes | What was changed |
| `metrics` | object | yes | Evaluation metrics |
| `decision` | string | yes | `promoted` or `rejected` |
| `lesson` | string | yes | What was learned |
| `parent_experiment` | string | no | Parent experiment ID |
| `related_experiments` | array | no | Related experiment IDs |
| `failure_modes` | array | no | Classified failure modes |

**Returns:** Confirmation with updated search index status.

**Side effects:**

* Updates `experiment_graph.json`.
* Updates `search_index.json`.
* Appends to `lessons.md` if the lesson is novel.
* Appends to `failed_directions.md` or `successful_patterns.md` as appropriate.

---

## Resources

### `experiment://graph/{run_id}`

The full experiment graph for a run. Read-only.

### `experiment://memory/{run_id}`

The memory documents (lessons, failed directions, successful patterns) for a run. Read-only for the optimizer; updated via `record_experiment`.

---

## Context Budget Management

The MCP server is responsible for respecting context budgets:

* `get_planner_context` must fit within the configured `max_tokens`.
* When content exceeds the budget, prioritize: (1) current objective/policy, (2) current best metrics, (3) failed directions, (4) successful patterns, (5) branch summaries, (6) individual experiment details.
* Full experiment details (patches, evaluations) are only included on explicit request via `get_experiment_details`.

---

## Staleness Detection

The server must detect when cached evaluation results may be stale:

* Track the hash of the evaluator file at the time of each evaluation.
* Track the hash of the dataset directory at the time of each evaluation.
* When either has changed since the recorded evaluation, flag the experiment as potentially stale.
* The experiment planner should be aware of staleness when making decisions.

---

## Indexing Strategy

The search index (`search_index.json`) is a lightweight structured index built from:

* Commit message fields (hypothesis, change, result, lesson).
* Evaluation metrics (metric names, values, deltas).
* Failure mode classifications.
* Artifact kinds modified.
* Branch lineage.

The index supports:

* Keyword search over hypotheses and lessons.
* Metric-range queries.
* Failure-mode filtering.
* Artifact-kind filtering.
* Branch-scoped queries.

The index is updated incrementally by `record_experiment`. Full reindexing is available via a CLI command:

```bash
clo experiments reindex <run-id>
```

---

## Implementation Notes

* The MCP server runs locally alongside the optimizer.
* It operates on the local Git repository — no external services required.
* It should start automatically when the optimizer starts and stop when the optimizer finishes.
* Heavy artifacts (raw outputs, traces) are not served through the MCP server. They are accessed directly from the filesystem when needed by the evaluation pipeline.
* The server must handle concurrent reads safely but does not need to support concurrent writes (single optimizer worker is the default).
