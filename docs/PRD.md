# PRD: Closed-Loop Plugin Optimizer

This document incorporates all design decisions from the spec interview, subsequent review, and the Agent Framework architecture revision.

---

## 1. Product Summary

Build a runtime-agnostic, Git-native optimization system that improves independently packaged AI capabilities called **plugins**. A plugin may contain an agent graph, Microsoft Agent Framework workflow, skills, executors, tools, hooks, scripts, prompts, configuration, or other implementation artifacts. The optimizer does not assume a specific runtime. It operates through adapters and requires only that a target plugin has a runnable entrypoint, a declared input/output contract, an evaluator, an optimization surface, and a Git-backed experiment history.

The product consists of:

1. A reusable **optimizer core** — an Agent Framework workflow that plans experiments, proposes changes, evaluates candidates, and records results.
2. A canonical **CLI** (`clo`) for scaffolding, triggering execution, and inspecting experiment history.
3. Runtime adapters, starting with a simple CLI adapter.
4. **Agent Skills** that provide structured retrieval over Git-backed experiment lineage for the optimizer's agent phases.

### Naming

The product name is **Closed-Loop Plugin Optimizer**. The CLI executable is `clo`.

### Operating assumptions

* Runtime-agnostic with respect to plugin execution, Git-native with respect to experiment lineage.
* Operates on a target plugin contained in a Git repository.
* Git history is the authoritative experiment record. Every evaluated candidate produces an experiment commit. Candidates that fail validation before evaluation are not committed as experiments.
* Deterministic infrastructure owns evaluation orchestration, Git operations, and working-tree mutation.
* LLM agents (with attached skills) propose hypotheses, diagnoses, changes, summaries, and reports. They do not authorize or execute infrastructure operations directly.

### Implementation language

**Python 3.12+**.

Recommended stack:

| Component | Choice |
|-----------|--------|
| CLI framework | Typer |
| Data models | Pydantic |
| Config formats | YAML + JSON Schema |
| Git operations | Subprocess `git` (no GitPython) |
| Workflow orchestration | Microsoft Agent Framework (`agent-framework`) |
| LLM provider | Azure OpenAI via `agent-framework` + `azure-identity` |
| Agent capabilities | Agent Framework Skills |
| Tests | pytest |
| Package management | uv |

Python is chosen because the optimizer is primarily:

* Filesystem orchestration, subprocess execution, JSON/YAML handling.
* LLM agent invocations with structured output parsing.
* Evaluation orchestration and report generation.
* Workflow graph construction and execution.

Python has the strongest ecosystem for Agent Framework, eval tooling integration, and rapid iteration on agent phases.

### Deferred to post-v1

* Thin coding-agent interfaces (Claude Code, Codex, VS Code). The CLI with structured `--output json` is the v1 interface. A skill can wrap it later.
* `clo package` command. Users run `clo apply` and then use their normal build/publish tooling.
* Multi-branch experiment exploration. v1 is linear single-branch.
* Docker container isolation. v1 uses git worktrees only.
* In-process Python callable evaluator interface. v1 is subprocess-only.
* Memory compaction, commit squashing, and branch pruning.
* Staleness detection for evaluator/dataset changes.
* Multi-provider LLM support. v1 uses Azure OpenAI exclusively.

### Companion documents

* [Spec Interview Guide](SPEC_INTERVIEW_GUIDE.md)
* [Implementation Spec Template](IMPLEMENTATION_SPEC_TEMPLATE.md)
* [Experiment History MCP Server](EXPERIMENT_HISTORY_MCP.md) — legacy spec; v1 replaces MCP with Agent Skills (see §10).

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

This product creates a controlled optimization harness where a plugin is evaluated, modified, re-evaluated, and recorded with measurable outcomes and constraint satisfaction tracked across all experiments.

---

## 3. Product Goals

### Primary goals

* Improve a target plugin using an evaluator and Git-backed experiment history.
* Support runtime independence through adapters.
* Enforce stable input/output contracts via optimization surface declarations.
* Record all experiment history as Git commits with structured metadata.
* Enable the optimizer to reason over prior experiments and avoid duplication.
* Derive "best experiment" from history at query time — no mutable promotion state.
* Ground all decisions in evaluation outcomes, not implementation aesthetics.

### Non-goals

* Do not build a general autonomous coding agent.
* Do not require a specific plugin runtime.
* Do not let the optimizer mutate protected contracts by default.
* Do not make LLM judgment the sole authority for determining best experiment.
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

The outer loop and workflow graph that runs the optimization. It orchestrates agent executors, manages git worktrees, runs evaluation via the adapter, records experiments as git commits, and checks stop conditions. The "best" experiment is derived from git history at query time using the policy's objective criteria.

### Executor

An async function decorated with `@executor(id="...")` that receives a typed message, does work, and emits the next message. Executors form the nodes of the workflow graph. Each executor either performs deterministic work (evaluation, git operations) or hosts an Agent with Skills for LLM-powered reasoning.

### Agent with Skills

An LLM agent (`OpenAIChatCompletionClient.as_agent(...)`) with attached Skills that provide structured tool access. The agent autonomously decides which skill scripts to call and iterates until satisfied. This is the default pattern for LLM-calling executors — it provides self-correction, tool use, and iterative reasoning rather than one-shot LLM calls.

### Skill

A capability bundle: a name, description, instructional content, and callable scripts. Skills are attached to agents via `SkillsProvider`. Each skill teaches the agent *when* and *how* to use its scripts. Skills enable progressive disclosure — the agent sees skill descriptions and digs into specific scripts as needed.

### Runtime adapter

A component that knows how to validate a plugin and invoke evaluation for a specific runtime. The adapter owns evaluation invocation. CLO triggers evaluation and receives metrics — it does not manage plugin outputs, datasets, or intermediate artifacts.

v1 adapter: `cli`.

### Evaluator

A user-supplied executable that runs the plugin and assesses its outputs. The evaluator is invoked by the adapter. CLO does not call the evaluator directly. CLO only sees the structured metrics result.

### Git-backed experiment lineage

The authoritative experiment history. Every experiment is a Git commit in a reserved namespace. The commit message carries the structured experiment narrative: hypothesis, changes, metrics, and lesson. The commit diff is the patch. The "best" experiment is derived from history using the policy's objective criteria — it is not tracked as mutable state.

### Evaluation as the business language

All optimizer decisions are explained in terms of metric movement, failure modes, constraints, and lessons learned. Not in terms of code quality or aesthetics.

---

## 5. Architecture

### Workflow graph + Agents with Skills

```
Outer Loop (Python driver)
  ├── derives run state from git history (best, stall count, stop conditions)
  ├── invokes single-iteration workflow
  └── repeats until stop condition met

Single-Iteration Workflow (Agent Framework graph)
  ├── failure_analyst executor (Agent + Skills)
  ├── experiment_planner executor (Agent + Skills)
  ├── patch_proposer executor (Agent + Skills, iterates with validate)
  ├── evaluator executor (deterministic — adapter subprocess)
  └── memory_summarizer executor (one-shot LLM call)

Deterministic Logic (utility functions, not graph nodes)
  ├── surface compliance checking
  ├── syntax validation
  ├── git worktree lifecycle
  ├── git commit operations
  ├── best-experiment derivation from history
  ├── stop condition evaluation
  ├── secrets scoping and redaction
  └── memory file writes
```

Agents propose. Deterministic code validates, executes, commits, and enforces policy.

### Optimization loop

```
outer loop:
  1. derive run state from git history (best metrics, stall count, iteration count)
  2. check stop conditions → continue or stop
  3. invoke single-iteration workflow:
     a. failure_analyst agent analyzes last evaluation vs. best-so-far
     b. experiment_planner agent proposes hypothesis + target surfaces
        - if planner recommends stop → break
     c. core creates git worktree from experiment branch
     d. patch_proposer agent writes changes (iterates with validate skill internally)
     e. core calls adapter.run_and_evaluate(worktree) → EvaluationResult
     f. core commits experiment with structured commit message
     g. memory_summarizer produces lessons from experiment
     h. core writes memory updates to clo/memory/
     i. core removes worktree
  4. yield iteration result
  5. loop back to step 1
```

### Agent phase design

Each agent phase is an **Agent with Skills** hosted inside an executor:

* An Agent receives focused context for its role (not full conversation history).
* Skills provide structured tool access (file reading, validation, history search).
* The agent iterates autonomously with its skills until it produces a result.
* A typed Pydantic response model constrains the final output.

Benefits:

* Self-correction — agents retry with their validate/read tools rather than failing.
* Context control — each agent sees only relevant data via its skills.
* Cost efficiency — no accumulated cross-phase conversation.
* Debuggability — each executor has clean input/output messages.
* Testability — executors testable via `._original_func` with mocked context.

Exception: `memory_summarizer` uses a direct LLM call (no skills needed — truly one-shot reasoning).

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

`aggregate_metrics` and `passed` are the hard contract. Optional fields provide richer signal to the failure analyst and planner agents; those phases degrade gracefully when optional fields are absent.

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

Experiment run configuration. Defines objective, constraints, stop conditions, optimizer settings, and optional surface constraints. The policy is committed on the experiment branch at run start and is immutable for the duration of that run. Different policies can target different optimization strategies against the same plugin.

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

constraints:
  max_cost_per_case_usd: 0.10
  max_latency_p95_ms: 5000

stop_conditions:
  max_iterations: 20              # default: 20
  target_score: null              # default: disabled
  no_improvement_after: null      # default: disabled
  budget_exceeded_usd: null       # default: disabled

optimizer:
  deployment: gpt-4o             # Azure OpenAI deployment name
  temperature: 0.2
  log_llm_content: false          # opt-in full prompt/response logging

secrets:
  provider: env
  redact_in_logs: true
```

#### Best experiment derivation

The "best" experiment is not tracked as mutable state during a run. It is derived from git history at query time:

1. Scan all experiment commits on the run's branch.
2. Filter to experiments where `passed: true` in the evaluation result.
3. Apply the policy's objective criteria (maximize/minimize primary_metric).
4. Apply hard constraints — exclude experiments violating any constraint threshold.
5. The experiment with the best primary_metric value satisfying all constraints is "best."

This means every experiment is valuable data regardless of whether it improved metrics. There is no "promoted/rejected" binary — just experiments with recorded outcomes.

#### Stop conditions

| Condition | Triggers when | Default |
|-----------|--------------|---------|
| `max_iterations` | Total evaluated experiments reaches limit | 20 |
| `target_score` | Primary metric reaches or exceeds target | Disabled |
| `no_improvement_after` | N consecutive evaluated experiments with no improvement over current best | Disabled |
| `budget_exceeded_usd` | Estimated total LLM cost exceeds limit | Disabled |

The loop stops on the first condition met. The stall counter for `no_improvement_after` is derived from git history (count of consecutive experiments since the last one that improved over the running best). Validation failures that prevent evaluation do not count toward iteration limits or stall counters.

---

## 8. Candidate Isolation

### v1: Git worktrees

The optimizer creates a git worktree from the experiment branch for each candidate. The agent writes files directly in the worktree. The deterministic core validates the diff, runs evaluation, and commits.

Flow:

```
1. Core creates worktree from experiment branch
2. Patch proposer agent writes files directly in worktree (using its write skill)
3. Patch proposer agent validates internally (using its validate skill — iterates until clean or gives up)
4. Core runs adapter.run_and_evaluate() in worktree
5. Core commits experiment result
6. Core removes worktree
```

The patch proposer operates within the declared optimization surface. It may read any file in the worktree for context (via its read skill), but may only write files within declared surface entries (specific files or declared directory patterns). It does not have shell access, git access, network access, or access to secrets. Surface compliance is enforced by the patch proposer's validate skill, which checks the diff before the agent considers itself done.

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
      ├── baseline commit (policy snapshot)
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

The commit message is the primary experiment record. Each commit includes Git trailers at the end for machine-parseable metadata. The human-readable body is the narrative record; the trailers are the structured record. `git log --format='%(trailers:key=CLO-Primary-After)'` extracts trailer fields efficiently.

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

Lesson:
Table structure instructions help recall, but latency increased slightly.

CLO-Run: run-20260511-143022
CLO-Experiment: exp-001
CLO-Passed: true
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

Lesson:
Temperature 0.3 causes degenerate sampling loops in this model.

CLO-Run: run-20260511-143022
CLO-Experiment: exp-003
CLO-Passed: false
CLO-Primary-Metric: field_f1
CLO-Primary-Before: 0.846
CLO-Primary-After: N/A
```

Every evaluated experiment is committed — successful or failed. The only experiments that don't get commits are those that fail validation before reaching evaluation (the patch proposer agent couldn't produce a valid candidate even after iterating with its validate skill).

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

## 10. Agent Skills

Skills provide structured tool access to agents in the optimization workflow. Each skill bundles related scripts with instructional content that teaches the agent when and how to use them.

### Skill architecture

```
Agent (e.g., failure_analyst)
  ↕ SkillsProvider
Skills (e.g., history-explorer)
  ↕ script calls
Git history / filesystem / validation logic
```

Skills replace the MCP server from earlier designs. Instead of an external process exposing tools via protocol, skills are bundled directly with the agents that need them. This is simpler, faster (no IPC), and provides better context (skill instructions guide the agent's reasoning).

### Skills by agent

#### Failure Analyst agent

| Skill | Scripts | Purpose |
|-------|---------|---------|
| `history-explorer` | `search_experiments`, `get_experiment_details`, `get_metrics_trend` | Search past experiments for patterns, compare metrics across iterations |

#### Experiment Planner agent

| Skill | Scripts | Purpose |
|-------|---------|---------|
| `history-explorer` | `search_experiments`, `get_experiment_details`, `get_metrics_trend` | Understand what's been tried, avoid repetition |
| `memory-reader` | `read_lessons`, `read_failed_directions`, `search_memory` | Consult accumulated learnings and known dead ends |
| `surface-explorer` | `list_surfaces`, `describe_surface` | Understand what can be changed and what each surface does |

#### Patch Proposer agent

| Skill | Scripts | Purpose |
|-------|---------|---------|
| `surface-reader` | `list_surfaces`, `read_file`, `read_directory` | Read current state of optimization surface files |
| `patch-writer` | `write_file` | Write proposed changes to worktree |
| `patch-validator` | `validate_syntax`, `validate_surface_compliance`, `diff_summary` | Check work before declaring done — agent iterates until clean |

#### Memory Summarizer

No skills — one-shot LLM call. Receives experiment record, produces lessons.

### Skill design principles

- Scripts return **strings** (the agent reads them as tool output).
- Read-only skills are separated from write skills.
- Validation skills enable self-correction loops.
- Skill `content` fields include rules, formats, and workflow guidance.
- Related scripts are bundled into one skill (e.g., all validation checks in `patch-validator`).

### Skill implementation pattern

```python
from agent_framework import Skill

history_explorer = Skill(
    name="history-explorer",
    description="Search and analyze experiment history from git commits.",
    content="""\
Use this skill to understand what has been tried before.

## Scripts
- `search_experiments` — Find experiments matching criteria
- `get_experiment_details` — Full details of one experiment
- `get_metrics_trend` — Primary metric values across recent experiments

## When to use
- Before diagnosing: check if similar failures occurred before
- Before planning: verify hypothesis hasn't been tried and failed
""",
)

@history_explorer.script(name="search_experiments", description="Search experiments by keyword or metric range")
def search_experiments(query: str = "", min_metric: float = None, max_results: int = 10) -> str:
    # Reads from git log, returns formatted results
    ...
```

---

## 11. Validation

Validation is enforced by the **patch proposer agent's `patch-validator` skill**. The agent iterates with its validate skill until changes are clean:

1. **Surface compliance.** `git diff --stat` against baseline — every changed file must be in the declared optimization surface.
2. **Syntax validity.** Each changed file parses correctly for its type (JSON, YAML, Python `ast.parse`, etc.).
3. **Adapter validation.** `adapter.validate(worktree, manifest)` — runtime-specific structural checks.

If the patch proposer agent cannot produce a valid candidate after iterating with its validate skill, the experiment is abandoned (not committed) and the loop continues. Validation failures do not count toward iteration limits.

---

## 12. Error Handling

Three failure categories:

| Category | Example | Response |
|----------|---------|----------|
| **Validation failure** | Agent wrote invalid YAML, changed protected file | Patch proposer agent retries via its validate skill. If it cannot self-correct, experiment is abandoned (not committed). Does not count toward iteration limit. |
| **Execution failure** | Adapter returns non-zero exit, timeout, OOM | Commit as experiment with `CLO-Passed: false`. Counts toward `max_iterations`. Failure details available to failure analyst via history-explorer skill. |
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
| `clo optimize` | Run the optimization loop (builds and runs the Agent Framework workflow) |
| `clo apply` | Apply best experiment's changes to working tree (cherry-pick from experiment branch, excluding `clo/traces/` and `clo/memory/`). `--include-memory` to also apply memory. |
| `clo status` | Show current run state, best metrics, experiment count |
| `clo history` | List all experiments on a run's branch |
| `clo show <experiment>` | One experiment's full details + diff |
| `clo lessons` | Display memory files |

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

Azure OpenAI via the Agent Framework client. A utility function provides the client:

```python
from azure.identity import DefaultAzureCredential
from openai_chat_completion_client import OpenAIChatCompletionClient

def get_openai_client(deployment: str) -> OpenAIChatCompletionClient:
    return OpenAIChatCompletionClient(
        endpoint=os.environ["AZURE_AI_PROJECT_ENDPOINT"],
        credential=DefaultAzureCredential(),
        deployment=deployment,
    )
```

For Agent-based executors, the client is used to create an agent:

```python
client = get_openai_client(deployment)
agent = client.as_agent(
    name="failure-analyst",
    instructions=SYSTEM_PROMPT,
    context_providers=[SkillsProvider(skills=[history_explorer])],
)
```

For the one-shot memory summarizer, the client is used directly:

```python
client = get_openai_client(deployment)
response = client.chat.completions.create(
    model=deployment,
    messages=[...],
    response_format={"type": "json_object"},
)
```

### Cost tracking

Cost is tracked per-executor via token counts from response metadata. A `CostTracker` accumulates input/output tokens and estimated cost across the run for budget enforcement and reporting. The outer loop checks `budget_exceeded_usd` against the tracker after each iteration.

### Authentication

* Local: `az login` → `DefaultAzureCredential()` picks up CLI token.
* Cloud: Managed Identity → same `DefaultAzureCredential()` code works.
* Environment: `AZURE_AI_PROJECT_ENDPOINT` (required), `AZURE_OPENAI_DEPLOYMENT_NAME` (optional, policy overrides).

---

## 16. Logging and Observability

### Terminal output

Structured progress to stderr during `clo optimize`:

```
[run-001] Starting optimization: primary_metric=field_f1, direction=maximize
[run-001] Baseline evaluation: field_f1=0.780, passed=true
[run-001:exp-001] Hypothesis: Preserve table row order in extraction prompt
[run-001:exp-001] Patch proposer: 2 files written, validated clean
[run-001:exp-001] Evaluating... field_f1=0.812 (+0.032)
[run-001:exp-002] Hypothesis: Add column header anchoring
[run-001:exp-002] Evaluating... field_f1=0.846 (+0.034)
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
│       ├── core/               # outer loop, git ops, secrets, memory I/O
│       │   ├── git_ops.py
│       │   ├── isolation.py
│       │   ├── memory.py
│       │   ├── secrets.py
│       │   ├── progress.py
│       │   └── run_loop.py     # outer loop driver
│       ├── workflow/            # Agent Framework graph
│       │   ├── messages.py     # dataclass messages between executors
│       │   ├── executors.py    # @executor functions
│       │   ├── workflow.py     # WorkflowBuilder assembly + runner
│       │   └── conditions.py   # edge condition functions
│       ├── skills/             # Skills attached to agents
│       │   ├── history_explorer.py
│       │   ├── memory_reader.py
│       │   ├── surface_explorer.py
│       │   ├── surface_reader.py
│       │   ├── patch_writer.py
│       │   └── patch_validator.py
│       ├── agents/             # Agent setup (instructions + skill wiring)
│       │   ├── failure_analyst.py
│       │   ├── experiment_planner.py
│       │   ├── patch_proposer.py
│       │   └── memory_summarizer.py
│       ├── adapters/
│       │   ├── base.py         # RuntimeAdapter Protocol
│       │   └── cli_process.py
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
| `best` | The experiment with the best primary metric satisfying all constraints, derived from git history. |
| `applied` | Best experiment's changes applied to the user's working tree via `clo apply`. |

v1 does not use branch-local best or release candidate concepts (single linear branch, no holdout gating).

---

## 19. Test Strategy

Three test layers:

**Unit tests — deterministic logic + skills (no LLM, no subprocess):**
* Surface compliance validation: given a diff and a surface declaration, pass/reject correctly.
* Syntax validation: given a file and type, detect errors.
* Best-experiment derivation: given a set of experiment records and a policy, correct result.
* Commit message parsing: extract structured fields from commit messages.
* Secrets scoping and redaction.
* Skill scripts: each script returns correct data given filesystem/git state.
* Edge condition functions: given a message, route correctly.

**Integration tests — workflow + git + adapter (mocked LLM):**
* Full loop with mocked agents (canned outputs via `._original_func` + mock context), real git, real CLI adapter, trivial plugin/evaluator.
* Worktree lifecycle: create, write, validate, commit, clean up.
* Resume after simulated crash.
* `clo init`, `clo validate`, `clo evaluate`, `clo apply` end-to-end.
* Stop conditions: each triggers correctly from derived git state.
* Validation failure: patch_proposer mock fails to produce valid candidate → experiment not committed, loop continues.
* Execution failure: evaluator returns non-zero → committed with `CLO-Passed: false`.

**Agent smoke tests — optional, expensive, real LLM:**
* Not run in CI. Manual or nightly.
* Verify agent + skill combinations produce valid outputs with real Azure OpenAI.
* Verify patch_proposer iterates with validate skill and self-corrects.

### Testing patterns (Agent Framework)

```python
# Test executors directly via ._original_func
async def test_failure_analyst():
    msg = IterationInput(...)
    ctx = AsyncMock()
    with patch("clo.agents.failure_analyst.get_openai_client", return_value=mock_client):
        await failure_analyst_executor._original_func(msg, ctx)
    ctx.send_message.assert_called_once()

# Test skills as pure functions
def test_search_experiments(tmp_path):
    # Set up git repo with experiment commits
    result = search_experiments(query="temperature", max_results=5)
    assert "temperature" in result

# Test edge conditions
def test_stop_condition(history_with_stall):
    assert _should_stop(history_with_stall, policy) is True
```

---

## 20. Design Decisions Log

Resolved during spec interview and architecture revision:

| # | Decision | Resolution |
|---|----------|------------|
| 1 | Implementation language | Python 3.12+, uv, Typer, Pydantic, subprocess git |
| 2 | Plugin execution model | Batch-primary, single input wraps to list |
| 3 | Candidate isolation | Git worktree only. Docker sandboxing is future work. |
| 4 | Evaluator interface | Subprocess only. `clo init evaluator` scaffolds template. |
| 5 | Patch format | No structured patch. Agent writes files in worktree. Git diff is the patch. |
| 6 | Experiment branching | Linear single-branch for v1. Tree with fan-out is future work. |
| 7 | Agent orchestration | Microsoft Agent Framework: executor graph + agents with skills. |
| 8 | LLM provider | Azure OpenAI exclusively via Agent Framework client + DefaultAzureCredential. |
| 9 | Secrets | Env vars with strict scoping and redaction. |
| 10 | CLI commands | init, scaffold, validate, evaluate, optimize, apply, status, history, show, lessons. Package deferred. |
| 11 | Adapter interface | 2 methods: validate, run_and_evaluate. Adapter invokes evaluator only; evaluator calls plugin. |
| 12 | Dataset management | Not CLO's concern. Adapter/evaluator owns data. |
| 13 | EvaluationResult | aggregate_metrics + passed required. evaluator_version, failure_summary, failure_modes, details optional. |
| 14 | Validation | Surface compliance + syntax + adapter.validate(). Enforced by patch_proposer's validate skill. |
| 15 | Stop condition defaults | max_iterations=20. All others disabled by default. |
| 16 | Experiment storage | Git commits are the record. No per-experiment directory. No state file. |
| 17 | Traces | Adapter passes trace dir to evaluator. Traces committed on experiment branch, excluded from `clo apply`. |
| 18 | Error handling | Three tiers: validation (agent self-corrects), execution (commit as experiment), infrastructure (abort). |
| 19 | Logging | Structured progress to stderr, `--output json` for machines, git commits persisted. |
| 20 | `clo init` vs `clo scaffold` | `clo init` creates `clo/` only. `clo scaffold` creates example plugin with files outside `clo/`. |
| 21 | Memory compaction | Append-only for v1. Compaction/squashing/pruning is future work. |
| 22 | Test strategy | Three layers: unit (no LLM), integration (mock agents), smoke (real LLM, manual). |
| 23 | Manifest vs policy | Separate files. Manifest = plugin identity. Policy = run configuration. |
| 24 | Surface declaration | In manifest. Supports file and directory entries. Constrainable by policy per-run. |
| 25 | Policy as run config | Committed on experiment branch at run start. Immutable for the run. |
| 26 | New files in surface | Directory patterns in surface allow file creation within declared boundaries. |
| 27 | Concurrent runs | Supported naturally via separate branches and worktrees. |
| 28 | Run ID | Timestamp-based (e.g., `run-20260511-143022`). |
| 29 | `clo evaluate` standalone | One-shot eval on working tree, no git operations. |
| 30 | Resumability | Resume from last commit. Clean up orphaned worktrees. No mid-iteration state. |
| 31 | Evaluator command contract | Evaluator receives `--plugin-dir`, `--manifest`, `--policy`, `--trace-dir`. Prints `EvaluationResult` JSON to stdout. |
| 32 | Commit metadata | Git trailers (`CLO-Run`, `CLO-Experiment`, `CLO-Passed`, etc.) for machine-parseable commit metadata. |
| 33 | Patch proposer boundary | May only write within declared surface. No shell/git/network/secrets access. Surface compliance enforced by validate skill. |
| 34 | Memory commit/apply | Memory committed on experiment branch per experiment. `clo apply` excludes memory by default. `--include-memory` to opt in. |
| 35 | Promotion gate eliminated | No mutable "best" state. Best experiment derived from git history at query time using policy criteria. |
| 36 | MCP server replaced by Skills | Experiment history access via Agent Skills attached directly to agents, not external MCP process. |
| 37 | Sanity repair folded into patch proposer | No separate repair phase. Patch proposer agent iterates with validate skill internally. |
| 38 | Outer loop + workflow pattern | Python outer loop re-invokes single-iteration Agent Framework workflow. Inspired by BMW hackathon optimizer. |
| 39 | Agent with Skills as default | LLM-calling executors use Agent + Skills for self-correction and tool access. One-shot LLM call only for memory summarizer. |
