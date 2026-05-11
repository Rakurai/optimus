# PRD: Closed-Loop Plugin Optimizer

This document incorporates all design decisions from the spec interview and subsequent review.

---

## 1. Product Summary

Build a runtime-agnostic, Git-native optimization system that improves independently packaged AI capabilities called **plugins**. A plugin may contain an agent graph, Microsoft Agent Framework workflow, skills, executors, tools, hooks, scripts, prompts, configuration, or other implementation artifacts. The optimizer does not assume a specific runtime. It operates through adapters and requires only that a target plugin has a runnable entrypoint, a declared input/output contract, an evaluator, an optimization surface, and a Git-backed experiment history.

The product consists of:

1. A reusable **optimizer core** — an agent system that plans experiments, proposes changes, evaluates candidates, and records results.
2. A canonical **CLI** (`clo`).
3. Runtime adapters, starting with a simple CLI adapter.
4. An **Experiment History MCP Server** that provides structured retrieval over Git-backed experiment lineage for the optimizer's agent phases.

### Naming

The product name is **Closed-Loop Plugin Optimizer**. The CLI executable is `clo`.

### Operating assumptions

* Runtime-agnostic with respect to plugin execution, Git-native with respect to experiment lineage.
* Operates on a target plugin contained in a Git repository.
* Git history is the authoritative experiment record. Every evaluated candidate produces an experiment commit. Candidates that fail validation before evaluation are not committed as experiments.
* Deterministic infrastructure owns validation, evaluation orchestration, Git operations, promotion decisions, and working-tree mutation.
* LLM agents propose hypotheses, diagnoses, changes, summaries, and reports. They do not authorize or execute.

### Implementation language

**Python 3.12+**.

Recommended stack:

| Component | Choice |
|-----------|--------|
| CLI framework | Typer |
| Data models | Pydantic |
| Config formats | YAML + JSON Schema |
| Git operations | Subprocess `git` (no GitPython) |
| MCP server | Python MCP SDK |
| LLM provider abstraction | LiteLLM |
| Tests | pytest |
| Package management | uv |

Python is chosen because the optimizer is primarily:

* Filesystem orchestration, subprocess execution, JSON/YAML handling.
* LLM provider calls with structured output parsing.
* Evaluation orchestration and report generation.
* MCP server implementation.

Python has the strongest ecosystem for LLM SDKs, eval tooling integration, and rapid iteration on agent phases.

### Deferred to post-v1

* Thin coding-agent interfaces (Claude Code, Codex, VS Code). The CLI with structured `--output json` is the v1 interface. A skill can wrap it later.
* `clo package` command. Users run `clo apply` and then use their normal build/publish tooling.
* Microsoft Agent Framework adapter. The adapter interface is defined; the MS Agent Framework implementation is future work.
* Multi-branch experiment exploration. v1 is linear single-branch.
* Docker container isolation. v1 uses git worktrees only.
* In-process Python callable evaluator interface. v1 is subprocess-only.
* Memory compaction, commit squashing, and branch pruning.
* Pareto promotion mode. v1 supports `constrained_objective`, `threshold`, and `weighted_score`.
* Staleness detection for evaluator/dataset changes.
* Additional MCP tools (search, branch summary, graph, etc.).

### Companion documents

* [Spec Interview Guide](SPEC_INTERVIEW_GUIDE.md)
* [Implementation Spec Template](IMPLEMENTATION_SPEC_TEMPLATE.md)
* [Experiment History MCP Server](EXPERIMENT_HISTORY_MCP.md) — full spec; v1 implements a reduced tool set (see §10).

---

## 2. Problem Statement

Teams building AI plugins and agentic capabilities often struggle to improve them systematically. Optimization usually happens manually through ad hoc edits and subjective testing.

Current failure modes:

* No consistent definition of what the plugin is allowed to change.
* Optimization is tied to a specific framework or coding agent.
* Evaluations are not consistently run before and after candidate changes.
* Candidate changes are accepted without controlled comparison against a baseline.
* Experiment history is scattered across logs, branches, and chat transcripts.
* Coding agents may rewrite too much of the repo without respecting contracts.
* Optimizing agents have no memory of what was tried before.

This product creates a controlled optimization harness where a plugin is evaluated, modified, re-evaluated, and only promoted when it improves measurable outcomes without violating constraints.

---

## 3. Product Goals

### Primary goals

* Improve a target plugin using an evaluator and Git-backed experiment history.
* Support runtime independence through adapters.
* Enforce stable input/output contracts via optimization surface declarations.
* Record all experiment history as Git commits with structured metadata.
* Enable the optimizer to reason over prior experiments and avoid duplication.
* Keep promotion decisions deterministic and policy-driven.
* Ground all decisions in evaluation outcomes, not implementation aesthetics.

### Non-goals

* Do not build a general autonomous coding agent.
* Do not require a specific plugin runtime.
* Do not let the optimizer mutate protected contracts by default.
* Do not make LLM judgment the sole authority for promotion.
* Do not replace existing eval frameworks — integrate with them via subprocess.
* Do not manage datasets, splits, or data pipelines. That is the evaluator's concern.

---

## 4. Key Concepts

### Plugin

An independently packaged executable AI capability with:

* A manifest (`clo/manifest.json`).
* A runtime entrypoint.
* An input/output contract.
* A declared optimization surface (in the manifest).
* Optional declared secret requirements.

### Optimization surface

The declared subset of files the optimizer may modify, declared in the manifest. Any artifact type is a valid target: prompts, executors, tool bindings, configs, scripts, graph routing rules. The user controls what is editable and what is protected.

Surface entries may be specific files or directory patterns. Directory patterns allow the optimizer to create new files within declared boundaries without requiring a manifest update.

The optimization policy can further constrain the surface for a specific run via `surface_constraints`, restricting which surface IDs or kinds are active.

### Optimizer core

The deterministic infrastructure that runs the optimization loop. It orchestrates agent phases, manages git worktrees, validates changes, runs evaluation via the adapter, enforces promotion policy, and records experiments as git commits.

### Agent phases

LLM-powered phases that propose hypotheses, diagnoses, changes, and summaries. Each phase is a separate stateless LLM call with focused context and a typed Pydantic response model. The deterministic core passes structured data between phases.

### Runtime adapter

A component that knows how to validate a plugin and invoke evaluation for a specific runtime. The adapter owns evaluation invocation. CLO triggers evaluation and receives metrics — it does not manage plugin outputs, datasets, or intermediate artifacts.

v1 adapter: `cli`.

### Evaluator

A user-supplied executable that runs the plugin and assesses its outputs. The evaluator is invoked by the adapter. CLO does not call the evaluator directly. CLO only sees the structured metrics result.

### Git-backed experiment lineage

The authoritative experiment history. Every experiment is a Git commit in a reserved namespace. The commit message carries the structured experiment narrative: hypothesis, changes, metrics, decision, and lesson. The commit diff is the patch.

### Evaluation as the business language

All optimizer decisions are explained in terms of metric movement, failure modes, constraints, and lessons learned. Not in terms of code quality or aesthetics.

---

## 5. Architecture

### Deterministic core / agent boundary

```
Deterministic Core
  ├── manifest validation
  ├── surface compliance checking
  ├── syntax validation
  ├── git worktree lifecycle
  ├── adapter invocation
  ├── promotion gate
  ├── git commit operations
  ├── secrets scoping and redaction
  └── memory file writes

Agent Phases (separate stateless LLM calls)
  ├── failure analyst
  ├── experiment planner
  ├── patch proposer
  ├── sanity repair (on validation failure)
  └── memory summarizer
```

Agents propose. Deterministic code validates, executes, commits, promotes, and enforces policy.

### Optimization loop

```
loop:
  1. core calls failure_analyst(evaluation_results) → FailureAnalysis
  2. core calls experiment_planner(context, failure_analysis) → ExperimentPlan
  3. core checks stop conditions → continue or stop
  4. core creates git worktree from experiment branch
  5. core calls patch_proposer(plan, worktree_path) → agent writes files directly
  6. core validates: surface compliance + syntax + adapter.validate()
     6a. if validation fails → core calls sanity_repair(failure, worktree) → re-validate once
  7. core calls adapter.run_and_evaluate(worktree) → EvaluationResult
  8. core runs promotion gate on metrics
  9. core commits experiment (or records failure) with structured commit message
  10. core calls memory_summarizer(experiment_result) → MemoryUpdate
  11. core writes memory updates to clo/memory/
```

### Agent phase design

Each agent phase gets:

* A focused system prompt for that role.
* Only the context it needs (not full conversation history).
* A typed Pydantic response model.

Benefits:

* Context control — each phase sees only relevant data.
* Cost efficiency — no accumulated conversation.
* Debuggability — each phase has clean input/output.
* Model flexibility — different models per phase via policy config.

---

## 6. Runtime Adapter Interface

The adapter has two methods:

```python
class RuntimeAdapter(Protocol):
    def validate(self, plugin_dir: Path, manifest: Manifest) -> list[ValidationError]:
        """Check plugin is structurally valid for this runtime."""
        ...

    def run_and_evaluate(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> EvaluationResult:
        """Invoke the evaluator. Return structured metrics."""
        ...
```

The adapter owns evaluation invocation. CLO does not directly manage datasets, plugin outputs, or intermediate artifacts. For the CLI adapter, the evaluator is the single executable entry point for evaluation. It receives the plugin directory, manifest path, policy path, and trace directory. The evaluator may call the plugin entrypoint declared in the manifest, run datasets, collect outputs, and return an `EvaluationResult` JSON object. CLO only requires that `adapter.run_and_evaluate()` returns an `EvaluationResult`.

### EvaluationResult contract

```python
class EvaluationResult(BaseModel):
    aggregate_metrics: dict[str, float]     # required
    passed: bool                            # required
    evaluator_version: str | None = None    # optional — evaluator self-reports its version
    failure_summary: str | None = None      # optional
    failure_modes: list[str] | None = None  # optional
    details: dict[str, object] | None = None  # optional — intentionally open-ended: traces, case-level data, adapter-specific info
```

`aggregate_metrics` and `passed` are the hard contract. The promotion gate uses only these. Optional fields provide richer signal to the failure analyst and planner agents; those phases degrade gracefully when optional fields are absent.

`details` is the natural place for trace data — LLM call logs, intermediate outputs, step-by-step reasoning. Traces are critical for agent diagnosis quality but technically optional.

### CLI adapter (v1)

The CLI adapter invokes the evaluator as the single entry point for evaluation. The evaluator is responsible for calling the plugin, running datasets, collecting outputs, and returning structured metrics.

* `validate`: checks evaluator exists and is executable; checks plugin entrypoint declared in manifest exists.
* `run_and_evaluate`: invokes the evaluator with the standard argument contract (see below), captures and parses the JSON result.

#### Evaluator command contract

```bash
python clo/evaluator.py \
  --plugin-dir <worktree> \
  --manifest <worktree>/clo/manifest.json \
  --policy <worktree>/clo/policy.yaml \
  --trace-dir <worktree>/clo/traces
```

The evaluator must print a single `EvaluationResult` JSON object to stdout and exit 0 on success. Non-zero exit is treated as an execution failure.

---

## 7. Plugin Files

All CLO files live in a `clo/` directory within the plugin repository. `clo init` creates this directory; it does not touch any files outside it.

### `clo/manifest.json`

Handshake between optimizer and plugin. Declares the plugin's identity, runtime, contracts, optimization surface, and secret requirements. The manifest is relatively stable — it changes when the plugin's shape changes, not between optimization runs.

```json
{
  "id": "example-plugin",
  "name": "Example Plugin",
  "runtime": {
    "type": "cli",
    "entrypoint": "python plugin/run.py"
  },
  "contracts": {
    "input_schema": "plugin/schemas/input.schema.json",
    "output_schema": "plugin/schemas/output.schema.json"
  },
  "evaluation": {
    "evaluator": "clo/evaluator.py"
  },
  "surface": [
    {
      "id": "prompt.main",
      "kind": "prompt",
      "path": "plugin/prompts/main.md",
      "description": "Main task instruction prompt."
    },
    {
      "id": "prompts.*",
      "kind": "prompt",
      "path": "plugin/prompts/",
      "directory": true,
      "description": "Any prompt file in the prompts directory."
    },
    {
      "id": "config.runtime",
      "kind": "json_config",
      "path": "plugin/config/runtime.json",
      "description": "Runtime parameters."
    }
  ],
  "secrets": {
    "required": ["OPENAI_API_KEY"],
    "optional": ["LANGSMITH_API_KEY"]
  }
}
```

Surface entries may reference specific files or directories. Directory entries (`"directory": true`) allow the optimizer to create new files within that directory. Surface compliance checks validate that every changed file is either a declared file path or inside a declared directory path.

### `clo/policy.yaml`

Experiment run configuration. Defines objective, promotion rules, constraints, stop conditions, optimizer settings, and optional surface constraints. The policy is committed on the experiment branch at run start and is immutable for the duration of that run. Different policies can target different optimization strategies against the same plugin.

```yaml
objective:
  primary_metric: field_f1
  direction: maximize

# Optional: constrain which manifest surface entries are active for this run
surface_constraints:
  allowed_ids:
    - prompt.main
    - config.runtime
  # Or constrain by kind:
  # allowed_kinds:
  #   - prompt
  #   - json_config

promotion:
  mode: constrained_objective     # default mode
  min_improvement: 0.01
  constraints:
    max_cost_per_case_usd: 0.10
    max_latency_p95_ms: 5000
  reject_if_critical_field_regresses: true

stop_conditions:
  max_iterations: 20              # default: 20
  target_score: null              # default: disabled
  no_improvement_after: null      # default: disabled
  budget_exceeded_usd: null       # default: disabled

optimizer:
  provider: openai
  model: gpt-4o
  temperature: 0.2
  log_llm_content: false          # opt-in full prompt/response logging

secrets:
  provider: env
  redact_in_logs: true
```

#### Promotion modes

| Mode | Description | v1? |
|------|-------------|-----|
| `constrained_objective` | Maximize primary metric subject to constraints. Default. | Yes |
| `threshold` | Pass if all metrics above fixed thresholds. | Yes |
| `weighted_score` | Weighted combination of metrics. | Yes |
| `pareto` | Pareto frontier discovery. | Deferred |

`constrained_objective` behavior:

* Promoted if primary metric improved AND all hard constraints satisfied AND no critical field regression.
* Global best updated if primary metric strictly improved over current global best AND all constraints satisfied.

#### Stop conditions

| Condition | Triggers when | Default |
|-----------|--------------|---------|
| `max_iterations` | Total evaluated experiments reaches limit | 20 |
| `target_score` | Primary metric reaches or exceeds target | Disabled |
| `no_improvement_after` | N consecutive evaluated experiments with no improvement | Disabled |
| `budget_exceeded_usd` | Estimated total LLM cost exceeds limit | Disabled |

The loop stops on the first condition met. Validation failures do not count toward iteration limits or stall counters.

---

## 8. Candidate Isolation

### v1: Git worktrees

The optimizer creates a git worktree from the experiment branch for each candidate. The agent writes files directly in the worktree. The deterministic core validates the diff, runs evaluation, and commits or discards.

Flow:

```
1. Core creates worktree from experiment branch
2. Patch proposer agent writes files directly in worktree
3. Core runs: git diff --stat → validate against surface → syntax checks → adapter.validate()
4. Core runs adapter.run_and_evaluate() in worktree
5. Core commits experiment result or discards
6. Core removes worktree
```

No structured patch format. The agent writes files. Git diff is the patch. The commit is the record.

The patch proposer operates within the declared optimization surface. It may read any file in the worktree for context, but may only write files within declared surface entries (specific files or declared directory patterns). It does not have shell access, git access, network access, or access to secrets. Surface compliance is enforced by the deterministic core after the agent writes — the core validates the diff and rejects any changes outside the surface.

### Future: Docker sandboxing

Container isolation is documented as a future mode for untrusted plugins or strict sandboxing. The policy could declare `isolation: container`. Not implemented in v1.

---

## 9. Git-Backed Experiment Lineage

### Git namespace

```
refs/heads/clo/experiments/<run-id>
```

v1 uses a single linear branch per run. Multi-branch exploration (fan-out, cherry-pick combination) is future work.

### v1 branch structure

```
main
 └── clo/experiments/<run-id>
      ├── baseline commit
      ├── exp-001
      ├── exp-002
      └── exp-003
```

### Future: multi-branch exploration

Tree with bounded fan-out. Documented for future implementation:

* Each new hypothesis creates a branch from any prior state.
* Within a hypothesis branch, experiments are linear.
* `max_active_branches` and `max_branch_depth` bound exploration.
* Cherry-pick combines ideas from separate branches. Conflict = combination abandoned (not agent-resolved).

### Commit message format

The commit message is the primary experiment record. Each commit includes Git trailers at the end for machine-parseable metadata. The human-readable body is the narrative record; the trailers are the structured record. `git log --format='%(trailers:key=CLO-Decision)'` extracts trailer fields efficiently.

```
clo-exp: improve table extraction prompt

Hypothesis:
Preserving row order and column labels will improve invoice line-item recall.

Change:
Updated prompt.image_to_text with explicit table preservation instructions.

Result:
field_f1: 0.812 → 0.846
line_item_recall: 0.694 → 0.751
schema_validity: 1.0 → 1.0
latency_p95_ms: 4200 → 4350

Decision:
Promoted as new best.

Lesson:
Table structure instructions help recall, but latency increased slightly.

CLO-Run: run-20260511-143022
CLO-Experiment: exp-001
CLO-Decision: promoted
CLO-Primary-Metric: field_f1
CLO-Primary-Before: 0.812
CLO-Primary-After: 0.846
```

Failed experiments also get commits:

```
clo-exp: reduce extraction temperature

Hypothesis:
Lower temperature will reduce hallucinated fields.

Change:
config.extraction.temperature: 0.7 → 0.3

Result:
Execution failed — plugin timed out after 120s.

Decision:
Failed — execution error.

Lesson:
Temperature 0.3 causes degenerate sampling loops in this model.

CLO-Run: run-20260511-143022
CLO-Experiment: exp-003
CLO-Decision: failed
CLO-Primary-Metric: field_f1
CLO-Primary-Before: 0.846
CLO-Primary-After: N/A
```

### Traces

The evaluator receives a trace directory path (`--trace-dir`, pointing to `clo/traces/` in the worktree) and may dump trace data there. Traces are committed as part of the experiment commit on the experiment branch.

When `clo apply` cherry-picks the best experiment to the working tree, `clo/traces/` is excluded. Traces remain accessible in the experiment branch history but don't pollute the working tree.

`clo/traces/` is listed in `.gitignore` on the main branch.

### `clo/` directory structure (v1)

```
clo/
├── manifest.json           # plugin identity and surface declaration
├── policy.yaml             # experiment run configuration
├── evaluator.py            # user-implemented evaluator
├── traces/                 # evaluator trace output, committed per-experiment
└── memory/
    ├── lessons.md           # cross-experiment lessons (shared across runs)
    └── failed_directions.md # documented failed approaches (shared across runs)
```

The experiment history is git commits on the experiment branch. No per-experiment directory structure. No state file — run state is derived from git commit history on the experiment branch. Memory updates are committed on the experiment branch as part of each experiment commit. `clo apply` excludes both `clo/traces/` and `clo/memory/` by default — only plugin changes are applied. Use `clo apply --include-memory` to also apply accumulated memory to the working tree.

---

## 10. Experiment History MCP Server (v1)

The MCP server is a separate FastMCP process that provides a curated read interface over experiment history for external agents. It wraps CLI subcommands — each MCP tool calls the corresponding `clo` CLI command with `--output json` and returns the structured result.

The MCP server exists for agents that need structured access to experiment history without parsing git logs directly. The optimizer core itself does not use the MCP server — it reads and writes git and `clo/` files directly.

### Architecture

```
External agent (calling agent, coding-agent skill, etc.)
  ↕ MCP protocol
Experiment History MCP Server (FastMCP, separate process)
  ↕ calls CLI subcommands
clo CLI
  ↕ parses
Git commit history + clo/ files
```

### v1 tools (4 read-only)

| MCP Tool | Wraps CLI | Purpose |
|----------|-----------|--------|
| `get_experiment_history` | `clo history --output json` | Parsed list of all experiments on a run's branch: hypothesis, metrics, decision, lesson per experiment |
| `get_experiment_details` | `clo show <experiment> --output json` | One experiment's full parsed commit: message fields + diff |
| `get_run_state` | `clo status --output json` | Run state derived from git: status, current best, iteration count, stop condition proximity |
| `get_lessons` | `clo lessons --output json` | Memory docs: lessons and failed directions |

All tools are read-only. The optimizer core writes directly (git commits, memory files). The MCP server is a read interface for external consumers.

### Deferred tools

The following tools from [EXPERIMENT_HISTORY_MCP.md](EXPERIMENT_HISTORY_MCP.md) are deferred to post-v1:

* `search_experiments` — ≤20 experiments fit in context
* `get_active_branches` — single branch in v1
* `get_branch_summary` — single branch in v1
* `check_staleness` — implement when evaluator versioning matters

The interface is designed so adding these tools is additive, not a rewrite.

---

## 11. Validation

One validation step, not separate "patch validation" and "sanity checks":

1. **Surface compliance.** `git diff --stat` against baseline — every changed file must be in the declared optimization surface.
2. **Syntax validity.** Each changed file parses correctly for its type (JSON, YAML, Python `ast.parse`, etc.).
3. **Adapter validation.** `adapter.validate(worktree, manifest)` — runtime-specific structural checks.

If validation fails, the sanity repair agent gets one attempt. If repair fails, the experiment is discarded and logged. Validation failures do not count toward iteration limits.

---

## 12. Error Handling

Three failure categories:

| Category | Example | Response |
|----------|---------|----------|
| **Validation failure** | Agent wrote invalid YAML, changed protected file | Sanity repair agent gets one retry. If still fails, skip, log, continue. |
| **Execution failure** | Adapter returns non-zero exit, timeout, OOM | Commit as failed experiment (`Decision: failed`). Counts toward `max_iterations`. Failure details available to failure analyst. |
| **Infrastructure failure** | Git operation fails, worktree can't be created, disk full | Abort run. The last committed experiment is the recovery point. |

Execution failures are experiments — they produce useful signal for the planner and failure analyst. Validation failures are not experiments.

---

## 13. Secrets Management

Env vars only for v1.

* Optimizer reads secrets from its environment.
* Adapter passes only secrets declared in `secrets.required` (from manifest) to the plugin subprocess.
* Undeclared secrets are not passed — the optimizer's own API keys are not leaked to the plugin.
* `redact_in_logs: true` scans all logged output for declared secret values and replaces with `[REDACTED]`.
* Secrets are never written to `clo/` files or commit messages.
* Missing required secrets = immediate abort before the run starts.

---

## 14. CLI Commands (v1)

| Command | Purpose |
|---------|---------|
| `clo init --runtime <type>` | Initialize `clo/` directory for an existing plugin: manifest, policy, evaluator template |
| `clo scaffold plugin <name> --runtime <type>` | Scaffold a complete example plugin with `clo/` metadata and sample plugin files outside `clo/` |
| `clo validate` | Check manifest, surface, evaluator, policy, secrets — everything needed before an optimization run |
| `clo evaluate` | Run the evaluator against current plugin state. Baseline measurement. |
| `clo optimize` | Run the optimization loop |
| `clo apply` | Apply best experiment's changes to working tree (cherry-pick from experiment branch, excluding `clo/traces/` and `clo/memory/`). `--include-memory` to also apply memory. |
| `clo status` | Show current run state, best metrics, experiment count |

All commands support `--output json` for machine-readable output. `clo optimize` emits structured progress events as JSON lines on stderr.

### CLI output contract

* Exit 0 = success. The command's typed result object is printed as JSON to stdout.
* Exit non-zero = failure. A `CLIError` JSON object is printed to stderr:

```python
class CLIError(BaseModel):
    code: str                              # machine-readable UPPER_SNAKE_CASE
    message: str                           # human-readable description
    details: dict[str, object] | None = None
```

* Streaming progress (e.g., `clo optimize`) uses JSON lines on stderr; final `RunResult` on stdout.

### Deferred

* `clo package` — packaging is runtime-specific; users use their normal tooling after `clo apply`.

---

## 15. LLM Provider Integration

LiteLLM provides the provider abstraction. A thin wrapper handles:

* Model/provider injection from policy config.
* Structured output parsing via Pydantic response models.
* Retry with backoff (including re-prompt on validation error).
* Token counting for context budget management.
* Cost tracking per call for run reporting.

Each agent phase calls: `call_llm(messages, response_model: type[T], config: LLMConfig) -> LLMCallResult[T]`.

`LLMCallResult[T]` wraps the parsed response with per-call metadata: input/output tokens, cost in USD, and latency. A `CostTracker` accumulates these across the run for budget enforcement and reporting.

LLM calls are logged with token counts, cost, and latency. Full prompt/response content is logged only when `optimizer.log_llm_content: true`.

---

## 16. Logging and Observability

### Terminal output

Structured progress to stderr during `clo optimize`:

```
[run-001] Starting optimization: primary_metric=field_f1, direction=maximize
[run-001] Baseline evaluation: field_f1=0.780, passed=true
[run-001:exp-001] Hypothesis: Preserve table row order in extraction prompt
[run-001:exp-001] Validating... ok
[run-001:exp-001] Evaluating... field_f1=0.812 (+0.032) promoted
[run-001:exp-002] Hypothesis: Add column header anchoring
[run-001:exp-002] Evaluating... field_f1=0.846 (+0.034) promoted
[run-001:exp-003] Hypothesis: Reduce extraction temperature
[run-001:exp-003] Evaluating... failed — execution error
[run-001] Stopped: max_iterations reached (20)
[run-001] Best: exp-002, field_f1=0.846
```

With `--output json`: progress events as JSON lines on stderr, final result as JSON on stdout.

### Persisted

* Git commit messages — authoritative experiment record.
* `clo/memory/` — lessons and failed directions (shared across runs).
* `clo/traces/` — evaluator trace output (per-experiment, committed on experiment branch).

No state file. Run state is derived from git commit history.

### Resumability

If `clo optimize` is interrupted (Ctrl-C, crash, reboot), it resumes from the last committed experiment on the experiment branch. Orphaned worktrees from prior crashes are cleaned up on restart. No mid-iteration state is written — the only durable checkpoint is the git commit.

---

## 17. Repository Archetypes

### Optimizer repository

```
closed-loop-plugin-optimizer/
├── docs/
├── src/
│   └── clo/
│       ├── core/               # deterministic core
│       │   ├── git_ops.py
│       │   ├── validator.py
│       │   ├── promotion_gate.py
│       │   ├── isolation.py
│       │   └── run_loop.py
│       ├── agents/             # agent phases
│       │   ├── failure_analyst.py
│       │   ├── experiment_planner.py
│       │   ├── patch_proposer.py
│       │   ├── sanity_repair.py
│       │   └── memory_summarizer.py
│       ├── adapters/
│       │   └── cli_process.py
│       ├── mcp_server/         # FastMCP server wrapping CLI commands
│       ├── cli/                # Typer CLI
│       └── models/             # Pydantic models
├── tests/
├── examples/
└── pyproject.toml
```

### Target plugin repository

```
example-plugin/
├── plugin/
│   ├── run.py
│   ├── prompts/
│   ├── config/
│   └── schemas/
└── clo/                        # created by clo init
    ├── manifest.json
    ├── policy.yaml
    ├── evaluator.py
    ├── traces/                 # created per-experiment on experiment branch
    └── memory/                 # created on first run
        ├── lessons.md
        └── failed_directions.md
```

---

## 18. State Vocabulary

| Term | Meaning |
|------|---------|
| `baseline` | Plugin state at the start of an optimization run. |
| `candidate` | Isolated patched plugin state being validated or evaluated. |
| `experiment` | A planned and recorded attempt to improve the plugin. Every evaluated candidate is an experiment. |
| `global best` | Best experiment in the run according to promotion policy. |
| `applied` | Best experiment's changes applied to the user's working tree via `clo apply`. |

v1 does not use branch-local best or release candidate concepts (single linear branch, no holdout gating).

---

## 19. Test Strategy

Three test layers:

**Unit tests — deterministic core (no LLM, no subprocess):**
* Surface compliance validation: given a diff and a surface declaration, pass/reject correctly.
* Syntax validation: given a file and type, detect errors.
* Promotion gate: given metrics and a policy, correct decision for each mode.
* Commit message parsing: extract structured fields from commit messages.
* Secrets scoping and redaction.

**Integration tests — deterministic core + git + adapter (no LLM):**
* Full loop with mock agents (canned Pydantic outputs), real git, real CLI adapter, trivial plugin/evaluator.
* Worktree lifecycle: create, write, validate, commit, clean up.
* Resume after simulated crash.
* `clo init`, `clo validate`, `clo evaluate`, `clo apply` end-to-end.

**Agent smoke tests — optional, expensive, real LLM:**
* Not run in CI. Manual or nightly.
* Verify agent prompts + response models produce valid Pydantic output with configured model.

---

## 20. Design Decisions Log

Resolved during spec interview:

| # | Decision | Resolution |
|---|----------|------------|
| 1 | Implementation language | Python 3.12+, uv, Typer, Pydantic, subprocess git |
| 2 | Plugin execution model | Batch-primary, single input wraps to list |
| 3 | Candidate isolation | Git worktree only. Docker sandboxing is future work. |
| 4 | Default promotion mode | `constrained_objective` |
| 5 | Evaluator interface | Subprocess only. `clo init evaluator` scaffolds template. |
| 6 | LLM provider | LiteLLM with thin wrapper |
| 7 | Patch format | No structured patch. Agent writes files in worktree. Git diff is the patch. |
| 8 | Experiment branching | Linear single-branch for v1. Tree with fan-out is future work. |
| 9 | MCP server | Built for v1 with 4 read-only tools. Wraps CLI subcommands. |
| 10 | Agent orchestration | Separate stateless LLM calls per phase. Core orchestrates. |
| 11 | Secrets | Env vars with strict scoping and redaction. |
| 12 | CLI commands | init, scaffold, validate, evaluate, optimize, apply, status, history, show, lessons. Package deferred. |
| 13 | Adapter interface | 2 methods: validate, run_and_evaluate. Adapter invokes evaluator only; evaluator calls plugin. |
| 14 | Thin interfaces | Deferred. CLI with `--output json` is the v1 interface. Skill can wrap later. |
| 15 | Dataset management | Not CLO's concern. Adapter/evaluator owns data. |
| 16 | EvaluationResult | aggregate_metrics + passed required. evaluator_version, failure_summary, failure_modes, details optional. |
| 17 | Validation | One step: surface compliance + syntax + adapter.validate(). Sanity repair on failure. |
| 18 | Stop condition defaults | max_iterations=20. All others disabled by default. |
| 19 | Experiment storage | Git commits are the record. No per-experiment directory. No state file. |
| 20 | Traces | Adapter passes trace dir to evaluator. Traces committed on experiment branch, excluded from `clo apply`. |
| 21 | Error handling | Three tiers: validation (retry once), execution (commit as failed), infrastructure (abort). |
| 22 | Logging | Structured progress to stderr, `--output json` for machines, git commits persisted. |
| 23 | `clo init` vs `clo scaffold` | `clo init` creates `clo/` only. `clo scaffold` creates example plugin with files outside `clo/`. |
| 24 | Report writer | Dropped. Calling agent summarizes from MCP data. |
| 25 | Memory compaction | Append-only for v1. Compaction/squashing/pruning is future work. |
| 26 | Test strategy | Three layers: unit (no LLM), integration (mock agents), smoke (real LLM, manual). |
| 27 | Manifest vs policy | Separate files. Manifest = plugin identity. Policy = run configuration. |
| 28 | Surface declaration | In manifest. Supports file and directory entries. Constrainable by policy per-run. |
| 29 | Policy as run config | Committed on experiment branch at run start. Immutable for the run. |
| 30 | Repo changes between runs | New run forks from current HEAD. Old run apply uses cherry-pick. |
| 31 | New files in surface | Directory patterns in surface allow file creation within declared boundaries. |
| 32 | MCP server architecture | Separate FastMCP process. Read-only. Wraps CLI subcommands. |
| 33 | MCP tools | 4 read-only: get_experiment_history, get_experiment_details, get_run_state, get_lessons. |
| 34 | state.json | Dropped. All state derived from git commit history. |
| 35 | Concurrent runs | Supported naturally via separate branches and worktrees. |
| 36 | Run ID | Timestamp-based (e.g., `run-20260511-143022`). |
| 37 | `clo evaluate` standalone | One-shot eval on working tree, no git operations. |
| 38 | Resumability | Resume from last commit. Clean up orphaned worktrees. No mid-iteration state. |
| 39 | Agent phases | 5: failure analyst, experiment planner, patch proposer, sanity repair, memory summarizer. |
| 40 | Evaluator command contract | Evaluator receives `--plugin-dir`, `--manifest`, `--policy`, `--trace-dir`. Prints `EvaluationResult` JSON to stdout. |
| 41 | Commit metadata | Git trailers (`CLO-Run`, `CLO-Experiment`, `CLO-Decision`, etc.) for machine-parseable commit metadata. |
| 42 | Promotion modes scope | `constrained_objective`, `threshold`, `weighted_score` in v1. `pareto` deferred. |
| 43 | Patch proposer boundary | May only write within declared surface. No shell/git/network/secrets access. Surface compliance enforced post-write. |
| 44 | Memory commit/apply | Memory committed on experiment branch per experiment. `clo apply` excludes memory by default. `--include-memory` to opt in. |
