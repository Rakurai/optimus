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
        ep_exec["① experiment_planner executor"]
        pp_exec["② patch_proposer executor"]
        val_exec["③ validator executor"]
        run_exec["④ runner executor"]
        router_exec["⑤ result_router executor"]
        eval_exec["⑥ evaluation executor"]
        se_exec["⑦ success_evaluator executor"]
        fe_exec["⑧ failure_evaluator executor"]
        ms_exec["⑨ memory_summarizer executor"]

        ep_exec -->|PlanResult| pp_exec
        pp_exec -->|ProposerOutput| val_exec
        val_exec -->|ValidatorOutput| run_exec
        run_exec -->|RunOutput| router_exec
        router_exec -->|"RouterOutput(success)"| eval_exec
        eval_exec -->|EvalOutput| se_exec
        se_exec -->|SuccessEvalOutput| ms_exec
        router_exec -->|"RouterOutput(failure)"| fe_exec
        fe_exec -->|"repair"| pp_exec
        fe_exec -->|"FailureEvalOutput(revise)"| ms_exec
    end

    subgraph Agents["Agent Layer"]
        ep_agent["experiment_planner agent"]
        pp_agent["patch_proposer agent"]
        val_agent["validator agent (adversarial)"]
        se_agent["success_evaluator agent"]
        fe_agent["failure_evaluator agent"]
        fa_agent["failure_analyst agent"]
        ms_agent["memory_summarizer agent"]
    end

    subgraph Skills["Skills Layer"]
        hist["history_explorer"]
        memr["memory_reader"]
        surfr["surface_reader"]
        pw["patch_writer"]
        pv["patch_validator"]
        dr["diff_reader"]
    end

    subgraph Adapters["Adapter Layer"]
        protocol["PlatformAdapter Protocol"]
        generic["GenericPlatformAdapter"]
        clip["CLIProcessAdapter"]
        registry["Adapter Registry"]
    end

    subgraph Models["Models Layer (Pydantic v2)"]
        manifest["Manifest"]
        policy["Policy"]
        exprec["ExperimentRecord"]
        evalres["EvaluationResult"]
        runout["RunnerOutput"]
        agentmodels["FailureAnalysis / SuccessAnalysis / ExperimentPlan / ProposerResult / CommitEnvelope / MemoryUpdate"]
    end

    subgraph External["External Systems"]
        git["Git (subprocess)"]
        azure["Azure OpenAI"]
        runner["User Runner (subprocess)"]
        evaluator["User Evaluator (subprocess)"]
        plugin["Target Plugin"]
    end

    optimize --> runloop
    evaluate --> generic
    validate --> validator
    apply --> gitops
    status --> exphistory

    runloop --> gitops
    runloop --> exphistory
    runloop --> secrets
    runloop --> progress
    runloop -->|"builds IterationInput"| ep_exec
    ms_exec -->|"yields IterationOutput"| runloop

    ep_exec --> ep_agent
    pp_exec --> pp_agent
    val_exec --> val_agent
    run_exec --> generic
    router_exec --> generic
    eval_exec --> generic
    se_exec --> se_agent
    fe_exec --> fe_agent

    ep_agent --> hist
    ep_agent --> memr
    pp_agent --> surfr
    pp_agent --> pw
    pp_agent --> pv
    val_agent --> dr
    fa_agent --> hist
    fa_agent --> memr

    hist --> gitops
    pv --> validator
    generic --> runner
    generic --> evaluator
    runner --> plugin

    gitops --> git
    ep_agent --> azure
    pp_agent --> azure
    val_agent --> azure
    se_agent --> azure
    fe_agent --> azure
    ms_agent --> azure

    generic -.->|implements| protocol
    registry -.->|discovers| protocol
    generic --> clip
    runloop --> manifest
    runloop --> policy
    exphistory --> exprec
    generic --> evalres
    generic --> runout
    se_agent --> agentmodels
    fe_agent --> agentmodels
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
| `Manifest` | Plugin identity, runtime, contracts, optimization surface, secrets, platform config |
| `Policy` | Run configuration: objective, surface constraints, stop conditions, optimizer settings, platform policy |
| `ExperimentRecord` | Immutable record parsed from git commit trailers; `outcome: success \| revise \| abandoned` |
| `EvaluationResult` | Structured metrics returned by the plugin evaluator script |
| `RunnerOutput` | Raw stdout/stderr/exit/artifacts from the plugin runner script |
| `FailureAnalysis`, `SuccessAnalysis`, `ExperimentPlan`, `ProposerResult`, `CommitEnvelope`, `MemoryUpdate` | Typed agent outputs |

Deterministic orchestration. No LLM dependency.

- **`run_loop.py`** — Outer loop driver. Derives run state from git history, checks stop conditions, creates worktrees, invokes the iteration workflow, commits results, writes memory.
- **`git_ops.py`** — All git subprocess calls: branching, worktree lifecycle, commit with CLO trailers, experiment log reconstruction, memory file I/O.
- **`experiment_history.py`** — Pure parsing and derivation logic. Parses commit messages into `ExperimentRecord`s. Derives best experiment from history using policy criteria. Computes stall count. No I/O.
- **`plugin_context.py`** — Loads manifest/policy from disk, resolves plugin paths, finds experiment branches. Used by CLI commands and the run loop.
- **`validator.py`** — Surface compliance checking (changed files vs declared surface), syntax validation (JSON, YAML, Python `ast.parse`).
- **`secrets.py`** — Loads env vars, scopes secrets for plugin subprocess, redacts in logs.
- **`progress.py`** — Emits structured progress events to stderr.

### Workflow (`src/clo/workflow/`)

A single-iteration Agent Framework graph built by `build_iteration_workflow()`. Nine executors in a branching pipeline connected by typed dataclass messages:

```
IterationInput → [① experiment_planner] → PlanResult
                 [② patch_proposer]     → ProposerOutput
                 [③ validator]          → ValidatorOutput
                 [④ runner]             → RunOutput
                 [⑤ result_router]      → RouterOutput
                                          ├─ success → [⑥ evaluation] → [⑦ success_evaluator] → SuccessEvalOutput
                                          └─ failure → [⑧ failure_evaluator]
                                                       ├─ repair → back to ② (bounded)
                                                       └─ revise → FailureEvalOutput
                 [⑨ memory_summarizer]  → IterationOutput
```

The planner runs once at the start of each iteration. The validator runs a mechanical pre-check then an adversarial LLM agent. The result router calls `adapter.has_comparable_output()` to branch between success and failure paths. The failure evaluator can route back to the proposer for in-iteration repair (bounded by `repair_attempts_cap`). Every agent executor applies `adapter.post_process(role, output)` at its emit point. Constant-for-the-iteration state is stored in `IterationContext` via the `WorkflowContext` state bag.

The outer loop in `run_loop.py` invokes this workflow repeatedly until a stop condition is met.

### Agents (`src/clo/agents/`)

Each module provides `create_*_agent(deployment, skills)` which builds an Agent Framework agent backed by Azure OpenAI. Executors build per-iteration skills via factory closures (ADR-0004) and pass them in. Tests mock at the LLM boundary by patching `get_openai_client` (ADR-0003) — there are no separate mock functions.

| Agent | Skills | Role |
|-------|--------|------|
| `experiment_planner` | history_explorer, memory_reader | Propose a hypothesis, target surfaces, and change strategy |
| `patch_proposer` | surface_reader, patch_writer, patch_validator | Edit files directly in worktree |
| `validator` | diff_reader | Adversarial review of proposed changes against plan and policy |
| `success_evaluator` | — | Analyze successful evaluation results; produce commit envelope and learnings |
| `failure_evaluator` | — | Diagnose failures; decide repair (loop back) or revise (commit negative result) |
| `failure_analyst` | history_explorer, memory_reader | Diagnose why the last experiment failed or underperformed |
| `memory_summarizer` | — | Extract lessons and failed directions from all outcome types |

### Skills (`src/clo/skills/`)

Agent Framework `Skill` objects with `@skill.script()` methods exposed as LLM tools. Skills are built per-iteration via factory functions that close over context (worktree path, manifest, policy, branch) per ADR-0004.

| Skill | Scripts | Consumers |
|-------|---------|-----------|
| `history_explorer` | `search_experiments`, `get_experiment_details`, `get_metrics_trend`, `get_best_experiment` | failure_analyst, experiment_planner |
| `memory_reader` | `read_lessons`, `read_failed_directions`, `search_memory` | failure_analyst, experiment_planner |
| `surface_reader` | `list_surfaces`, `read_file`, `read_directory` | patch_proposer |
| `patch_writer` | `write_file` | patch_proposer |
| `patch_validator` | `validate_syntax`, `validate_surface_compliance`, `diff_summary` | patch_proposer |
| `diff_reader` | `read_diff` | validator |

### Adapters (`src/clo/adapters/`)

`PlatformAdapter` protocol with methods: `prompt_fragment()`, `context_provider()`, `validate()`, `run()`, `has_comparable_output()`, `evaluate()`, and `post_process()`. The `GenericPlatformAdapter` wraps today's behavior so existing plugins keep working. `CLIProcessAdapter` handles subprocess invocation for the plugin's `runner.py` and `evaluator.py` scripts. Adapter discovery via `registry.py` using `manifest.platform` (explicit import path or entry-point lookup).

### LLM (`src/clo/llm.py`)

Azure OpenAI client factory via `DefaultAzureCredential` + `AZURE_AI_PROJECT_ENDPOINT`. Provides `get_openai_client(deployment)` used by agent modules and `one_shot_structured_call()` for standalone LLM calls. `CostTracker` accumulates token usage and estimated cost for budget enforcement.

---

## Optimization Loop

```mermaid
flowchart TD
    Start([clo optimize]) --> LoadConfig[Load manifest + policy + secrets]
    LoadConfig --> CreateBranch["Create experiment branch\nclo/experiments/{run-id}"]
    CreateBranch --> Baseline["Run baseline evaluation\nadapter.run() + adapter.evaluate()"]
    Baseline --> CheckStop{Stop condition met?}

    CheckStop -->|No| CreateWT["Create git worktree\n.clo-worktrees/{exp-id}"]
    CreateWT --> BuildInput["Build IterationInput\n(history, best metrics, lessons)"]
    BuildInput --> RunWF["Run iteration workflow"]

    subgraph Workflow["Single Iteration (Agent Framework)"]
        direction TB
        EP["① Experiment Planner\nPropose hypothesis"]
        PP["② Patch Proposer\nEdit worktree directly"]
        VAL["③ Validator\nMechanical + adversarial check"]
        RUN["④ Runner\nadapter.run()"]
        ROUTER{"⑤ Result Router\nhas_comparable_output?"}
        EVAL["⑥ Plugin Evaluator\nadapter.evaluate()"]
        SE["⑦ Success Evaluator\nProduce commit envelope"]
        FE["⑧ Failure Evaluator\nDiagnose + route"]
        MS["⑨ Memory Summarizer\nExtract lessons"]

        EP --> PP --> VAL
        VAL -->|pass| RUN --> ROUTER
        VAL -.->|"high objection"| PP
        ROUTER -->|comparable| EVAL --> SE --> MS
        ROUTER -->|not comparable| FE
        FE -->|repair| PP
        FE -->|revise| MS
    end

    RunWF --> Workflow

    MS --> Commit["Commit experiment\nwith CLO-Outcome trailer"]
    Commit --> WriteMemory["Append lessons to\nclo/memory/"]
    WriteMemory --> CleanWT["Remove worktree"]
    CleanWT --> CheckStop

    VAL -.->|"validator burnout"| Abandon["Abandoned\n(marker commit)"]
    FE -.->|"repair burnout"| Abandon
    Abandon --> CleanWT

    CheckStop -->|"max_iterations\ntarget_score\nno_improvement\nbudget_exceeded\nmax_abandoned"| Done([RunResult])
```

---

## Git-Backed Experiment Lineage

Every experiment is a git commit on a dedicated branch. No database, no state file.

```mermaid
gitGraph
    commit id: "main"
    branch clo/experiments/run-20260511-143022
    commit id: "baseline (policy snapshot)"
    commit id: "exp-001: field_f1 0.780→0.812 success"
    commit id: "exp-002: field_f1 0.812→0.846 success ★ best"
    commit id: "exp-003: revise (hypothesis wrong)"
    commit id: "exp-004: abandoned (repair-burnout)"
    commit id: "exp-005: field_f1 0.846→0.839 success"
    checkout main
    merge clo/experiments/run-20260511-143022 id: "clo apply (exp-002 changes)" type: HIGHLIGHT
```

Commit messages carry structured CLO trailers (`CLO-Run`, `CLO-Experiment`, `CLO-Outcome`, `CLO-Primary-Before`, `CLO-Primary-After`) for machine-parseable history queries. Abandoned iterations additionally carry `CLO-Abandoned: <reason>`. The "best" experiment is derived at query time from `outcome == "success"` commits — no mutable promotion state.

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
    ├── runner.py               ← executes the plugin, emits RunnerOutput
    ├── evaluator.py            ← reads traces, emits EvaluationResult
    ├── traces/                 ← per-experiment evaluator output
    └── memory/
        ├── lessons.md          ← accumulated learnings
        └── failed_directions.md
```

---

## Error Handling

| Category | Example | Behavior |
|----------|---------|----------|
| **Validation failure** | Invalid YAML, wrote outside surface, adversarial high-severity objection | Validator retries proposer (bounded by `validator_retry_cap`). If unrecoverable → `Abandoned("validator-burnout")` marker commit. Does not count toward `max_iterations`. |
| **Execution failure** | Runner timeout, non-zero exit | Routed to `failure_evaluator`. Decides: `repair` (back to proposer, ≤3 attempts) or `revise` (committed with `CLO-Outcome: revise`). |
| **Repair burnout** | Repair attempts exceed `repair_attempts_cap` | `Abandoned("repair-burnout")` marker commit. Does not count toward `max_iterations`. |
| **Infrastructure failure** | Git error, disk full | Abort run. Last committed experiment is recovery point. |

---

## Key Design Principles

1. **Git as state** — experiment history is reconstructed from commit messages. No mutable state files.
2. **Agents propose, deterministic code decides** — LLM agents suggest changes; core validates, evaluates, and commits.
3. **Surface boundary enforcement** — agents can only modify files declared in the manifest's optimization surface.
4. **Evaluation as business language** — all decisions are grounded in metric movement, not code aesthetics.
5. **Resumable by design** — interrupted runs resume from the last committed experiment. No mid-iteration state.
6. **Platform-agnostic** — the `PlatformAdapter` protocol abstracts plugin execution, prompt addenda, and per-role context. Adapters contribute domain knowledge without forking the optimizer.
