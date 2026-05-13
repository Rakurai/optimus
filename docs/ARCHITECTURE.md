# Architecture

This document describes the runtime architecture of `clo` — a closed-loop plugin optimizer that autonomously improves LLM-based plugins using Git-backed experiment lineage.

---

## System Overview

```mermaid
graph TB
    subgraph CLI["CLI Layer (Typer)"]
        optimize["clo optimize"]
        evaluate["clo evaluate"]
        validate["clo validate"]
        apply["clo apply"]
        status["clo status / history / show"]
    end

    subgraph Core["Core Layer"]
        runloop["run_loop.optimize()"]
        gitops["git_ops"]
        exphistory["experiment_history"]
        validator["validator"]
        secrets["secrets"]
        progress["progress"]
    end

    subgraph Workflow["Iteration Workflow (Agent Framework Graph)"]
        direction TB
        fa_exec["① failure_analyst executor"]
        ep_exec["② experiment_planner executor"]
        pp_exec["③ patch_proposer executor"]
        ev_exec["④ evaluator executor"]
        ms_exec["⑤ memory_summarizer executor"]

        fa_exec -->|AnalysisResult| ep_exec
        ep_exec -->|PlanResult| pp_exec
        pp_exec -->|PatchOutput| ev_exec
        ev_exec -->|EvalOutput| ms_exec
    end

    subgraph Agents["Agent Layer"]
        fa_agent["failure_analyst agent"]
        ep_agent["experiment_planner agent"]
        pp_agent["patch_proposer agent"]
    end

    subgraph Skills["Skills Layer"]
        hist["history_explorer"]
        memr["memory_reader"]
        surfr["surface_reader"]
        pw["patch_writer"]
        pv["patch_validator"]
    end

    subgraph Adapters["Adapter Layer"]
        protocol["RuntimeAdapter Protocol"]
        clip["CLIProcessAdapter"]
    end

    subgraph Models["Models Layer (Pydantic v2)"]
        manifest["Manifest"]
        policy["Policy"]
        exprec["ExperimentRecord"]
        evalres["EvaluationResult"]
        agentmodels["FailureAnalysis / ExperimentPlan / PatchResult / MemoryUpdate"]
    end

    subgraph External["External Systems"]
        git["Git (subprocess)"]
        azure["Azure OpenAI"]
        evaluator["User Evaluator (subprocess)"]
        plugin["Target Plugin"]
    end

    optimize --> runloop
    evaluate --> clip
    validate --> validator
    apply --> gitops
    status --> exphistory

    runloop --> gitops
    runloop --> exphistory
    runloop --> secrets
    runloop --> progress
    runloop -->|"builds IterationInput"| fa_exec
    ms_exec -->|"yields IterationOutput"| runloop

    fa_exec --> fa_agent
    ep_exec --> ep_agent
    pp_exec --> pp_agent
    ev_exec --> clip
    ms_exec -.->|"deterministic"| ms_exec

    fa_agent --> hist
    fa_agent --> memr
    ep_agent --> hist
    ep_agent --> memr
    pp_agent --> surfr
    pp_agent --> pw
    pp_agent --> pv

    hist --> gitops
    pv --> validator
    clip --> evaluator
    evaluator --> plugin

    gitops --> git
    fa_agent --> azure
    ep_agent --> azure
    pp_agent --> azure

    clip -.->|implements| protocol
    runloop --> manifest
    runloop --> policy
    exphistory --> exprec
    clip --> evalres
    fa_agent --> agentmodels
    ep_agent --> agentmodels
    pp_agent --> agentmodels
```

---

## Layer Responsibilities

### CLI (`src/clo/cli/`)

Thin Typer commands. Each command loads the manifest/policy, delegates to core or adapter functions, and prints structured output. All commands support `--output json`. The CLI never contains business logic.

### Models (`src/clo/models/`)

Pydantic v2 data models shared across all layers. No behavior, no imports from other `clo` modules.

| Model | Purpose |
|-------|---------|
| `Manifest` | Plugin identity, runtime, contracts, optimization surface, secrets |
| `Policy` | Run configuration: objective, constraints, stop conditions, optimizer settings |
| `ExperimentRecord` | Immutable record parsed from git commit trailers |
| `EvaluationResult` | Structured metrics returned by the evaluator subprocess |
| `FailureAnalysis`, `ExperimentPlan`, `PatchResult`, `MemoryUpdate` | Typed agent outputs |

### Core (`src/clo/core/`)

Deterministic orchestration. No LLM dependency.

- **`run_loop.py`** — Outer loop driver. Derives run state from git history, checks stop conditions, creates worktrees, invokes the iteration workflow, commits results, writes memory.
- **`git_ops.py`** — All git subprocess calls: branching, worktree lifecycle, commit with CLO trailers, experiment log reconstruction, memory file I/O.
- **`experiment_history.py`** — Pure parsing and derivation logic. Parses commit messages into `ExperimentRecord`s. Derives best experiment from history using policy criteria. Computes stall count. No I/O.
- **`plugin_context.py`** — Loads manifest/policy from disk, resolves plugin paths, finds experiment branches. Used by CLI commands and the run loop.
- **`validator.py`** — Surface compliance checking (changed files vs declared surface), syntax validation (JSON, YAML, Python `ast.parse`).
- **`secrets.py`** — Loads env vars, scopes secrets for plugin subprocess, redacts in logs.
- **`progress.py`** — Emits structured progress events to stderr.

### Workflow (`src/clo/workflow/`)

A single-iteration Agent Framework graph built by `build_iteration_workflow()`. Five executors in a linear pipeline connected by typed dataclass messages:

```
IterationInput → [① failure_analyst] → AnalysisResult
                 [② experiment_planner] → PlanResult
                 [③ patch_proposer] → PatchOutput
                 [④ evaluator] → EvalOutput
                 [⑤ memory_summarizer] → IterationOutput
```

The first three executors build per-iteration skills, create an LLM agent, construct a prompt, and call `agent.run()` with structured output parsing. The evaluator delegates to the runtime adapter. The memory summarizer uses deterministic logic to derive experiment records and memory updates. Constant-for-the-iteration state is stored in `IterationContext` via the `WorkflowContext` state bag.

The outer loop in `run_loop.py` invokes this workflow repeatedly until a stop condition is met.

### Agents (`src/clo/agents/`)

Each module provides `create_*_agent(deployment, skills)` which builds an Agent Framework agent backed by Azure OpenAI. Executors build per-iteration skills via factory closures (ADR-0004) and pass them in. Tests mock at the LLM boundary by patching `get_openai_client` (ADR-0003) — there are no separate mock functions.

| Agent | Skills | Role |
|-------|--------|------|
| `failure_analyst` | history_explorer, memory_reader | Diagnose why the last experiment failed or underperformed |
| `experiment_planner` | history_explorer, memory_reader | Propose a hypothesis, target surfaces, and change strategy |
| `patch_proposer` | surface_reader, patch_writer, patch_validator | Write code changes in worktree; self-validate iteratively |

The `memory_summarizer` is not an LLM agent — it uses deterministic logic in its executor to derive experiment records and memory updates from metric comparisons.

### Skills (`src/clo/skills/`)

Agent Framework `Skill` objects with `@skill.script()` methods exposed as LLM tools. Skills are built per-iteration via factory functions that close over context (worktree path, manifest, policy, branch) per ADR-0004.

| Skill | Scripts | Consumers |
|-------|---------|-----------|
| `history_explorer` | `search_experiments`, `get_experiment_details`, `get_metrics_trend`, `get_best_experiment` | failure_analyst, experiment_planner |
| `memory_reader` | `read_lessons`, `read_failed_directions`, `search_memory` | failure_analyst, experiment_planner |
| `surface_reader` | `list_surfaces`, `read_file`, `read_directory` | patch_proposer |
| `patch_writer` | `write_file` | patch_proposer |
| `patch_validator` | `validate_syntax`, `validate_surface_compliance`, `diff_summary` | patch_proposer |

### Adapters (`src/clo/adapters/`)

`RuntimeAdapter` protocol with two methods: `validate()` and `run_and_evaluate()`. The only implementation is `CLIProcessAdapter`, which invokes the user's evaluator as a subprocess and parses the JSON `EvaluationResult` from stdout.

### LLM (`src/clo/llm.py`)

Azure OpenAI client factory via `DefaultAzureCredential` + `AZURE_AI_PROJECT_ENDPOINT`. Provides `get_openai_client(deployment)` used by agent modules and `one_shot_structured_call()` for standalone LLM calls. `CostTracker` accumulates token usage and estimated cost for budget enforcement.

---

## Optimization Loop

```mermaid
flowchart TD
    Start([clo optimize]) --> LoadConfig[Load manifest + policy + secrets]
    LoadConfig --> CreateBranch["Create experiment branch\nclo/experiments/{run-id}"]
    CreateBranch --> Baseline["Run baseline evaluation\nadapter.run_and_evaluate()"]
    Baseline --> CheckStop{Stop condition met?}

    CheckStop -->|No| CreateWT["Create git worktree\n.clo-worktrees/{exp-id}"]
    CreateWT --> BuildInput["Build IterationInput\n(history, best metrics, lessons)"]
    BuildInput --> RunWF["Run iteration workflow"]

    subgraph Workflow["Single Iteration (Agent Framework)"]
        direction TB
        FA["① Failure Analyst\nDiagnose last result"]
        EP["② Experiment Planner\nPropose hypothesis"]
        PP["③ Patch Proposer\nWrite + validate changes"]
        EV["④ Evaluator\nRun adapter.run_and_evaluate()"]
        MS["⑤ Memory Summarizer\nExtract lessons"]
        FA --> EP --> PP --> PP
        PP -->|valid| EV --> MS
        PP -.->|"can't fix after retries"| Abandon["Abandon\n(not committed)"]
    end

    RunWF --> Workflow
    MS --> Commit["Commit experiment\nwith CLO-* trailers"]
    Commit --> WriteMemory["Append lessons to\nclo/memory/"]
    WriteMemory --> CleanWT["Remove worktree"]
    CleanWT --> CheckStop

    Abandon --> CleanWT

    CheckStop -->|"max_iterations\ntarget_score\nno_improvement\nbudget_exceeded"| Done([RunResult])
```

---

## Git-Backed Experiment Lineage

Every experiment is a git commit on a dedicated branch. No database, no state file.

```mermaid
gitGraph
    commit id: "main"
    branch clo/experiments/run-20260511-143022
    commit id: "baseline (policy snapshot)"
    commit id: "exp-001: field_f1 0.780→0.812 ✓"
    commit id: "exp-002: field_f1 0.812→0.846 ✓ ★ best"
    commit id: "exp-003: execution failed ✗"
    commit id: "exp-004: field_f1 0.846→0.839 ✓"
    checkout main
    merge clo/experiments/run-20260511-143022 id: "clo apply (exp-002 changes)" type: HIGHLIGHT
```

Commit messages carry structured CLO trailers (`CLO-Run`, `CLO-Experiment`, `CLO-Passed`, `CLO-Primary-Before`, `CLO-Primary-After`) for machine-parseable history queries. The "best" experiment is derived at query time — no mutable promotion state.

---

## Candidate Isolation

Each experiment candidate runs in an isolated git worktree:

```
repo/
├── .clo-worktrees/
│   └── exp-001/          ← isolated copy of experiment branch
│       ├── plugin/       ← agent writes changes here
│       └── clo/
│           ├── traces/   ← evaluator dumps traces
│           └── memory/
├── src/                  ← optimizer code (untouched)
└── clo/                  ← plugin metadata
```

The patch proposer agent may **read** any file in the worktree but may only **write** files within the declared optimization surface. Surface compliance is enforced by the `patch_validator` skill before evaluation.

---

## Plugin Directory Layout

```
plugin-root/
├── plugin/                     ← actual plugin code
│   ├── run.py                  ← runtime entrypoint
│   ├── prompts/                ← optimization surface
│   ├── config/                 ← optimization surface
│   └── schemas/                ← protected contracts
└── clo/                        ← optimizer metadata
    ├── manifest.json           ← plugin identity + surface declaration
    ├── policy.yaml             ← run configuration
    ├── evaluator.py            ← user evaluation script
    ├── traces/                 ← per-experiment evaluator output
    └── memory/
        ├── lessons.md          ← accumulated learnings
        └── failed_directions.md
```

---

## Error Handling

| Category | Example | Behavior |
|----------|---------|----------|
| **Validation failure** | Invalid YAML, wrote outside surface | Patch proposer retries via validate skill. If unrecoverable → abandon (no commit). Does not count toward iteration limit. |
| **Execution failure** | Evaluator timeout, non-zero exit | Committed as experiment with `CLO-Passed: false`. Counts toward `max_iterations`. Provides signal to future iterations. |
| **Infrastructure failure** | Git error, disk full | Abort run. Last committed experiment is recovery point. |

---

## Key Design Principles

1. **Git as state** — experiment history is reconstructed from commit messages. No mutable state files.
2. **Agents propose, deterministic code decides** — LLM agents suggest changes; core validates, evaluates, and commits.
3. **Surface boundary enforcement** — agents can only modify files declared in the manifest's optimization surface.
4. **Evaluation as business language** — all decisions are grounded in metric movement, not code aesthetics.
5. **Resumable by design** — interrupted runs resume from the last committed experiment. No mid-iteration state.
6. **Runtime-agnostic** — the adapter protocol abstracts plugin execution. CLO only sees `EvaluationResult`.
