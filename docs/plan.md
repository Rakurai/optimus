# Implementation Plan: Closed-Loop Plugin Optimizer (CLO)

## Context

Python 3.12+ project implementing a Git-native optimization harness for AI plugins. The system uses Microsoft Agent Framework for workflow orchestration, Azure OpenAI for LLM calls, and Agent Skills for structured tool access. The optimization loop evaluates, modifies, re-evaluates, and records plugin changes as Git commits.

---

## Build Order

Eight phases, ordered by dependency. Tests accompany each phase.

### Phase 0: Project Skeleton + Data Models

Establish package structure and all Pydantic models so every subsequent phase can import shared types.

**Files:**
```
pyproject.toml                            # uv, hatchling, scripts: clo = "clo.cli:app"
src/clo/__init__.py
src/clo/py.typed
src/clo/models/__init__.py
src/clo/models/manifest.py               # Manifest, SurfaceEntry, RuntimeConfig, ContractsConfig, EvaluationConfig, SecretsConfig
src/clo/models/policy.py                 # Policy, ObjectiveConfig, StopConditions, OptimizerConfig, SecretsPolicy, SurfaceConstraints, Constraints
src/clo/models/evaluation.py             # EvaluationResult, ExecutionConfig, ValidationError
src/clo/models/experiment.py             # ExperimentRecord, CommitTrailers, RunState
src/clo/models/agents.py                 # FailureAnalysis, ExperimentPlan, PatchResult, MemoryUpdate
src/clo/models/cli.py                    # CLIError
src/clo/core/__init__.py
src/clo/workflow/__init__.py
src/clo/skills/__init__.py
src/clo/agents/__init__.py
src/clo/adapters/__init__.py
src/clo/adapters/base.py                 # RuntimeAdapter Protocol (validate, run_and_evaluate)
src/clo/cli/__init__.py
tests/__init__.py
tests/conftest.py                         # shared fixtures
tests/test_models.py
```

**Key models:**
- `Manifest`: id, name, runtime (RuntimeConfig), contracts, evaluation, surface (list[SurfaceEntry]), secrets
- `SurfaceEntry`: id, kind, path, directory (bool=False), description
- `Policy`: objective, surface_constraints, constraints, stop_conditions, optimizer, secrets
- `EvaluationResult`: aggregate_metrics (dict[str,float]), passed (bool), + optional fields
- `ExperimentRecord`: parsed commit → run_id, experiment_id, hypothesis, change_description, metrics_before/after, passed, lesson, primary_metric, primary_before/after, commit_sha
- Agent I/O: FailureAnalysis, ExperimentPlan, PatchResult, MemoryUpdate
- `RuntimeAdapter` Protocol: validate() → list[ValidationError], run_and_evaluate() → EvaluationResult

**Tests:** Model instantiation, rejection of invalid data, JSON/YAML round-trip.

---

### Phase 1: Git Operations

Subprocess git wrapper — foundation for all state management.

**Files:**
```
src/clo/core/git_ops.py
tests/test_git_ops.py
```

**Key functions:**
- `run_git(*args, cwd)` — subprocess wrapper, raises `GitError`
- `init_repo`, `create_branch`, `checkout_branch`, `current_branch`, `branch_exists`, `get_head_sha`
- `commit_experiment(run_id, experiment_id, hypothesis, metrics, passed, lesson, ...)` — builds structured commit message with Git trailers, commits, returns sha
- `parse_commit_message(message) → ExperimentRecord` — extracts fields + CLO-* trailers
- `get_experiment_log(branch, cwd) → list[ExperimentRecord]` — all experiments on a branch
- `get_commit_diff(sha, cwd)` — full diff for one commit
- `get_diff_stat(cwd, baseline)` — list of changed file paths
- `derive_best_experiment(experiments, policy) → ExperimentRecord | None` — best from history using policy criteria
- `derive_stall_count(experiments, policy) → int` — consecutive experiments since last improvement

**Tests:** Real git in tmp_path — create repos, make commits, verify parsing round-trips. Test best-derivation with various metric patterns.

---

### Phase 2: Validator + Isolation + Best Derivation (parallel)

Three independent modules, all depend only on Phase 0 models and Phase 1 git_ops.

#### Phase 2a: Validator — `src/clo/core/validator.py`

- `check_surface_compliance(changed_files, surface, surface_constraints) → list[ValidationError]`
- `check_syntax(file_path) → list[ValidationError]` — dispatch by extension (.json, .yaml, .py)
- `validate_candidate(worktree_path, manifest, policy, adapter, baseline_ref) → list[ValidationError]`
- `resolve_effective_surface(manifest, policy) → list[SurfaceEntry]`
- `is_path_in_surface(path, surface) → bool` — handles file + directory entries

**Tests:** Surface compliance pass/fail cases, syntax validation per type, surface constraint filtering.

#### Phase 2b: Isolation — `src/clo/core/isolation.py`

- `create_worktree(repo_path, branch, worktree_name) → Path`
- `remove_worktree(repo_path, worktree_path)`
- `cleanup_orphaned_worktrees(repo_path, active_run_id) → list[Path]`
- `worktree_context(repo_path, branch, name)` — context manager, cleans on exit/exception

**Tests:** Create/remove lifecycle, cleanup of orphans, exception safety.

---

### Phase 3: CLI Adapter + Azure OpenAI Client (parallel, depend only on Phase 0)

#### Phase 3a: CLI Adapter — `src/clo/adapters/cli_process.py`

- `CLIProcessAdapter` implementing `RuntimeAdapter`:
  - `validate`: checks evaluator + entrypoint exist
  - `run_and_evaluate`: invokes evaluator with `--plugin-dir`, `--manifest`, `--policy`, `--trace-dir`, parses stdout JSON

**Test fixtures:**
```
tests/fixtures/trivial_evaluator.py       # returns canned EvaluationResult
tests/fixtures/failing_evaluator.py       # exits non-zero
```

**Tests:** Evaluator invocation, stdout parsing, failure handling, secrets scoping.

#### Phase 3b: Azure OpenAI Client — `src/clo/llm.py`

- `get_openai_client(deployment: str) → OpenAIChatCompletionClient`
- `CostTracker`: accumulates tokens and cost across a run
- `one_shot_llm_call(messages, response_model: type[T], deployment, temperature) → T` — for memory_summarizer (single structured call)

**Tests:** Mock Azure OpenAI client — verify parsing, cost accumulation.

---

### Phase 4: Skills + Agents

Skills provide tool access; agents wire skills to LLM clients.

**Files:**
```
src/clo/skills/__init__.py
src/clo/skills/history_explorer.py        # search_experiments, get_experiment_details, get_metrics_trend
src/clo/skills/memory_reader.py           # read_lessons, read_failed_directions, search_memory
src/clo/skills/surface_explorer.py        # list_surfaces, describe_surface
src/clo/skills/surface_reader.py          # list_surfaces, read_file, read_directory
src/clo/skills/patch_writer.py            # write_file
src/clo/skills/patch_validator.py         # validate_syntax, validate_surface_compliance, diff_summary
src/clo/agents/__init__.py
src/clo/agents/failure_analyst.py         # create_failure_analyst_agent()
src/clo/agents/experiment_planner.py      # create_experiment_planner_agent()
src/clo/agents/patch_proposer.py          # create_patch_proposer_agent()
src/clo/agents/memory_summarizer.py       # summarize_experiment() — one-shot LLM call
tests/test_skills.py
tests/test_agents.py
```

**Skills:** Each skill module exports a `Skill` object with decorated `@skill.script` functions.

**Agents:** Each agent module exports a `create_*_agent(deployment, ...)` function that returns an agent with appropriate skills wired via `SkillsProvider`.

**Tests:**
- Skills: test each script function directly (they're pure functions over git/filesystem state).
- Agents: mock the OpenAI client, verify correct skill wiring and system prompts.

---

### Phase 5: Workflow Graph + Run Loop

The orchestrator. After this phase, the optimization loop works end-to-end programmatically.

**Files:**
```
src/clo/workflow/__init__.py
src/clo/workflow/messages.py              # dataclass messages: IterationInput, AnalysisResult, PlanResult, PatchResult, EvalResult, IterationOutput
src/clo/workflow/executors.py             # @executor functions: failure_analyst, experiment_planner, patch_proposer, evaluator, memory_summarizer
src/clo/workflow/workflow.py              # build_iteration_workflow(), run_iteration()
src/clo/core/run_loop.py                  # run_optimization_loop() — outer loop
src/clo/core/memory.py                    # read/write lessons.md, failed_directions.md
src/clo/core/secrets.py                   # load, scope, redact
src/clo/core/progress.py                  # structured progress output (text + JSON lines)
tests/test_workflow.py
tests/test_run_loop.py
tests/test_memory.py
tests/test_secrets.py
```

**Workflow graph (single iteration):**
```python
def build_iteration_workflow():
    return (
        WorkflowBuilder(
            start_executor=failure_analyst_executor,
            checkpoint_storage=InMemoryCheckpointStorage(),
        )
        .add_edge(failure_analyst_executor, experiment_planner_executor)
        .add_edge(experiment_planner_executor, patch_proposer_executor)
        .add_edge(patch_proposer_executor, evaluator_executor)
        .add_edge(evaluator_executor, memory_summarizer_executor)
        .build()
    )
```

**Outer loop (`run_loop.py`):**
```python
async def run_optimization_loop(config) -> RunResult:
    # 1. Setup: create branch, run baseline eval, commit baseline
    # 2. Loop:
    #    a. Derive state from git (best, stall count, iteration count)
    #    b. Check stop conditions
    #    c. Build and run single-iteration workflow
    #    d. Commit experiment result
    #    e. Continue
    # 3. Return RunResult
```

**Messages (dataclasses):**
- `IterationInput`: repo_path, manifest, policy, history, best_metrics, baseline_eval, lessons, failed_directions, worktree_path
- `AnalysisResult`: failure_analysis (FailureAnalysis), pass-through fields
- `PlanResult`: experiment_plan (ExperimentPlan), stop_recommendation, pass-through fields
- `PatchOutput`: patch_result (PatchResult) or validation_failure, pass-through fields
- `EvalOutput`: evaluation_result (EvaluationResult), pass-through fields
- `IterationOutput`: experiment_record, memory_update

**Tests (critical):**
- Integration: temp git repo, trivial plugin, mock agents, real git, real CLI adapter → verify branch created, commits correct, best derived correctly, memory updated, worktrees cleaned
- Resume: run 2 iterations, derive state from git, verify correct state
- Stop conditions: each triggers correctly from derived history
- Validation failure: patch_proposer can't produce valid candidate → no commit, loop continues
- Execution failure: evaluator returns non-zero → committed with CLO-Passed: false

---

### Phase 6: CLI Commands

Typer commands — thin wrappers over core modules.

**Files:**
```
src/clo/cli/app.py                        # Typer app, global options
src/clo/cli/init_cmd.py
src/clo/cli/scaffold_cmd.py
src/clo/cli/validate_cmd.py
src/clo/cli/evaluate_cmd.py
src/clo/cli/optimize_cmd.py
src/clo/cli/apply_cmd.py
src/clo/cli/status_cmd.py
src/clo/cli/history_cmd.py
src/clo/cli/show_cmd.py
src/clo/cli/lessons_cmd.py
src/clo/cli/output.py                     # shared formatting (human vs --output json)
tests/test_cli.py
```

**Global options:** `--output` (text/json), `--plugin-dir` (default: cwd)

**Commands:**
- `init --runtime <type>` — creates `clo/` with manifest, policy, evaluator templates
- `scaffold plugin <name> --runtime <type>` — complete example plugin + `clo/`
- `validate` — checks manifest, surface, evaluator, policy, secrets
- `evaluate` — one-shot eval, prints EvaluationResult JSON to stdout, no git ops
- `optimize` — calls `run_optimization_loop`, streams progress to stderr
- `apply [--include-memory]` — applies best experiment's changes to working tree
- `status` — run state derived from git
- `history` — list all experiments
- `show <experiment>` — one experiment's full details + diff
- `lessons` — display memory files

**Tests:** CliRunner tests for each command. Scaffold output passes validate. All commands produce valid JSON with `--output json`.

---

### Phase 7: Examples + End-to-End

**Files:**
```
examples/invoice-extractor/               # complete example plugin
  plugin/run.py
  plugin/prompts/main.md
  plugin/config/runtime.json
  plugin/schemas/input.schema.json
  plugin/schemas/output.schema.json
  clo/manifest.json
  clo/policy.yaml
  clo/evaluator.py
tests/test_e2e.py
```

**Tests:**
- Golden path: full optimization run with mock agents, real git, real adapter
- `clo scaffold` output passes `clo validate` and `clo evaluate`
- Smoke test (`@pytest.mark.smoke`, not CI): real Azure OpenAI calls verify agents + skills produce valid output

---

## Dependency Graph

```
Phase 0 (models)
  ├──→ Phase 1 (git_ops)
  │      ├──→ Phase 2a (validator)  ─┐
  │      └──→ Phase 2b (isolation)  ─┼──→ Phase 5 (workflow + run_loop) → Phase 6 (CLI) → Phase 7 (E2E)
  ├──→ Phase 3a (CLI adapter) ──────────────────┘         ↑
  ├──→ Phase 3b (Azure OpenAI) → Phase 4 (skills + agents) ─┘
```

Phases 2a/2b are parallel. Phases 3a/3b are parallel with each other and with Phase 1/2. Phase 4 can start once 3b is done.

**Critical path:** 0 → 1 → 2 → 5 → 6

**Earliest viable loop:** After Phase 5 — `run_optimization_loop()` callable programmatically with mock agents.

---

## Risk Areas

1. **Patch proposer + validate skill iteration** — the agent must reliably self-correct. Test with intentionally invalid outputs to verify the skill-driven retry loop works.
2. **Commit message parsing** — structured format must parse reliably. Comprehensive test cases in Phase 1 (multi-line values, special characters, missing optional fields).
3. **Best-experiment derivation** — must correctly apply policy criteria (constraints, direction, metric comparison). Thorough unit tests.
4. **Resume state derivation** — reconstructing iteration count, stall counter from git log. Complex function, needs thorough testing.
5. **Cherry-pick with exclusions** for `clo apply` — git doesn't natively support this. Use `git diff` + `git apply` with path filtering, or cherry-pick then reset excluded paths.
6. **Agent Framework version pinning** — API surface changes between versions. Pin `agent-framework==1.2.1`.
7. **Azure OpenAI deployment availability** — tests must mock the client; smoke tests require a live deployment.

---

## Verification

After each phase, run: `uv run pytest tests/ -v`

End-to-end verification after Phase 6:
```bash
clo scaffold plugin test-plugin --runtime cli
cd test-plugin
clo validate
clo evaluate
# clo optimize (with real LLM or mock agents via env var)
```

After Phase 7: full integration test with mock agents verifies the complete loop.
