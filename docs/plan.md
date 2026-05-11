# Implementation Plan: Closed-Loop Plugin Optimizer (CLO)

## Context

Greenfield Python 3.12+ project implementing a Git-native optimization harness for AI plugins. The repo currently contains only `docs/` with a comprehensive PRD. The system evaluates, modifies, re-evaluates, and promotes plugin changes through a closed loop, recording all experiments as Git commits.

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
src/clo/models/policy.py                 # Policy, ObjectiveConfig, PromotionConfig, StopConditions, OptimizerConfig, SecretsPolicy, SurfaceConstraints
src/clo/models/evaluation.py             # EvaluationResult, ExecutionConfig, ValidationError
src/clo/models/experiment.py             # ExperimentRecord, CommitTrailers, RunState, ExperimentDecision (enum)
src/clo/models/agents.py                 # FailureAnalysis, ExperimentPlan, PatchResult, SanityRepairResult, MemoryUpdate
src/clo/models/cli.py                    # CLIError
src/clo/core/__init__.py
src/clo/agents/__init__.py
src/clo/adapters/__init__.py
src/clo/adapters/base.py                 # RuntimeAdapter Protocol (validate, run_and_evaluate)
src/clo/cli/__init__.py
src/clo/mcp_server/__init__.py
tests/__init__.py
tests/conftest.py                         # shared fixtures
tests/test_models.py
```

**Key models:**
- `Manifest`: id, name, runtime (RuntimeConfig), contracts, evaluation, surface (list[SurfaceEntry]), secrets
- `SurfaceEntry`: id, kind, path, directory (bool=False), description
- `Policy`: objective, surface_constraints, promotion, stop_conditions, optimizer, secrets
- `EvaluationResult`: aggregate_metrics (dict[str,float]), passed (bool), + optional fields
- `ExperimentRecord`: parsed commit → run_id, experiment_id, decision (enum), hypothesis, change_description, metrics_before/after, lesson, primary_metric, primary_before/after, commit_sha
- `ExperimentDecision`: enum(promoted, rejected, failed)
- Agent I/O: FailureAnalysis, ExperimentPlan, PatchResult, SanityRepairResult, MemoryUpdate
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
- `commit_experiment(run_id, experiment_id, decision, hypothesis, ...)` — builds structured commit message with Git trailers, commits, returns sha
- `parse_commit_message(message) → ExperimentRecord` — extracts fields + CLO-* trailers
- `get_experiment_log(branch, cwd) → list[ExperimentRecord]` — all experiments on a branch
- `get_commit_diff(sha, cwd)` — full diff for one commit
- `get_diff_stat(cwd, baseline)` — list of changed file paths

**Tests:** Real git in tmp_path — create repos, make commits, verify parsing round-trips. Test promoted/rejected/failed commit message variants.

---

### Phase 2: Validator + Promotion Gate + Isolation (parallel)

Three independent modules, all depend only on Phase 0 models and Phase 1 git_ops.

#### Phase 2a: Validator — `src/clo/core/validator.py`

- `check_surface_compliance(changed_files, surface, surface_constraints) → list[ValidationError]`
- `check_syntax(file_path) → list[ValidationError]` — dispatch by extension (.json, .yaml, .py)
- `validate_candidate(worktree_path, manifest, policy, adapter, baseline_ref) → list[ValidationError]`
- `resolve_effective_surface(manifest, policy) → list[SurfaceEntry]`
- `is_path_in_surface(path, surface) → bool` — handles file + directory entries

**Tests:** Surface compliance pass/fail cases, syntax validation per type, surface constraint filtering.

#### Phase 2b: Promotion Gate — `src/clo/core/promotion_gate.py`

- `PromotionDecision`: decision, reason, metric_deltas
- `evaluate_promotion(current, baseline, policy) → PromotionDecision`
- Mode-specific: `_constrained_objective`, `_threshold`, `_weighted_score`
- `check_global_best(current, global_best, policy) → bool`

**Tests:** Each mode with improvement/regression/constraint scenarios. Edge cases (zero improvement, missing metrics).

#### Phase 2c: Isolation — `src/clo/core/isolation.py`

- `create_worktree(repo_path, branch, worktree_name) → Path`
- `remove_worktree(repo_path, worktree_path)`
- `cleanup_orphaned_worktrees(repo_path, active_run_id) → list[Path]`
- `worktree_context(repo_path, branch, name)` — context manager, cleans on exit/exception

**Tests:** Create/remove lifecycle, cleanup of orphans, exception safety.

---

### Phase 3: CLI Adapter + LLM Wrapper (parallel, depend only on Phase 0)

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

#### Phase 3b: LLM Wrapper — `src/clo/llm.py`

- `call_llm(messages, response_model: type[T], config: LLMConfig, max_retries=3) → LLMCallResult[T]`
- `LLMCallResult[T]`: result, input_tokens, output_tokens, cost_usd, latency_ms
- `CostTracker`: accumulates costs across a run
- Retry with backoff on transient errors and Pydantic validation failures (re-prompt with error)

**Tests:** Mock litellm.completion — verify parsing, retry, cost accumulation.

---

### Phase 4: Agent Phases

Five agent functions, each a single stateless LLM call via `call_llm`.

**Files:**
```
src/clo/agents/failure_analyst.py
src/clo/agents/experiment_planner.py
src/clo/agents/patch_proposer.py
src/clo/agents/sanity_repair.py
src/clo/agents/memory_summarizer.py
tests/test_agents.py
```

Each module exports:
1. The real function (calls `call_llm`)
2. A `mock_*` function returning canned typed output for integration testing

**Signatures:**
- `analyze_failure(evaluation, baseline, history, manifest, policy, llm_config) → LLMCallResult[FailureAnalysis]`
- `plan_experiment(failure_analysis, history, manifest, policy, lessons, failed_directions, llm_config) → LLMCallResult[ExperimentPlan]`
- `propose_patch(plan, worktree_path, manifest, policy, llm_config) → LLMCallResult[PatchResult]`
  - Reads manifest + surface files from worktree, gets LLM to propose file contents, writes them to worktree
- `repair_validation(errors, worktree_path, manifest, policy, llm_config) → LLMCallResult[SanityRepairResult]`
- `summarize_experiment(experiment, evaluation, baseline, history, llm_config) → LLMCallResult[MemoryUpdate]`

**Tests:** Mock `call_llm`, verify correct message construction and typed output. Test mock functions return valid types.

---

### Phase 5: Run Loop — Minimal Viable Loop

The orchestrator. After this phase, the optimization loop works end-to-end programmatically.

**Files:**
```
src/clo/core/run_loop.py
src/clo/core/memory.py                    # read/write lessons.md, failed_directions.md
src/clo/core/secrets.py                   # load, scope, redact
src/clo/core/progress.py                  # structured progress output (text + JSON lines)
tests/test_run_loop.py
tests/test_memory.py
tests/test_secrets.py
```

**`run_loop.py` key interfaces:**
- `RunConfig`: manifest, policy, repo_path, run_id, llm_config, adapter
- `RunResult`: run_id, status, stop_reason, total_experiments, best_experiment, best_metrics, total_cost_usd, experiments
- `optimize(config, agent_overrides=None) → RunResult` — the main loop:
  1. Generate run_id, load manifest/policy, check secrets
  2. Create experiment branch `clo/experiments/<run-id>`
  3. Commit policy (baseline commit)
  4. Run baseline evaluation via adapter
  5. Clean up orphaned worktrees
  6. Loop: failure_analyst → planner → stop check → worktree → patch_proposer → validate (→ repair on fail) → adapter.run_and_evaluate → promotion gate → commit → memory_summarizer → write memory → cleanup worktree
  7. Return RunResult
- `derive_run_state(branch, policy, cwd) → RunState` — reconstruct state from git log (no state file)

**`memory.py`:** read_lessons, read_failed_directions, append_lessons, append_failed_directions. Markdown sections with `## Title` headings.

**`secrets.py`:** load_secrets (from env), redact, scope_secrets_for_plugin.

**`progress.py`:** ProgressEmitter with human-readable stderr + JSON lines modes.

**Tests (critical):**
- Integration: temp git repo, trivial plugin, mock agents, real git, real CLI adapter → verify branch created, commits correct, promotion decisions correct, memory updated, worktrees cleaned
- Resume: run 2 iterations, call `derive_run_state`, verify correct state
- Stop conditions: each triggers correctly
- Validation failure: mock patch_proposer writes outside surface → sanity repair called → discard on second failure, no iteration count
- Execution failure: evaluator returns non-zero → committed as failed experiment

---

### Phase 6: CLI Commands

Ten Typer commands — thin wrappers over core modules.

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
- `optimize` — calls run_loop.optimize, streams progress to stderr
- `apply [--include-memory]` — applies best experiment's changes to working tree (excludes traces/memory by default)
- `status` — run state from git
- `history` — list all experiments
- `show <experiment>` — one experiment's full details + diff
- `lessons` — display memory files

**Tests:** CliRunner tests for each command. Scaffold output passes validate. All commands produce valid JSON with `--output json`.

---

### Phase 7: MCP Server

Four read-only FastMCP tools wrapping CLI subcommands.

**Files:**
```
src/clo/mcp_server/server.py
src/clo/mcp_server/tools.py
tests/test_mcp_server.py
```

**Tools:**
- `get_experiment_history` → `clo history --output json`
- `get_experiment_details` → `clo show <id> --output json`
- `get_run_state` → `clo status --output json`
- `get_lessons` → `clo lessons --output json`

Each tool invokes CLI as subprocess, returns parsed JSON.

**Tests:** Tools tested against repo with committed experiments. Verify JSON matches CLI output.

---

### Phase 8: Examples + End-to-End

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
- Smoke test (`@pytest.mark.smoke`, not CI): real LLM calls verify agent prompts produce valid output

---

## Dependency Graph

```
Phase 0 (models)
  ├──→ Phase 1 (git_ops)
  │      ├──→ Phase 2a (validator)  ─┐
  │      ├──→ Phase 2b (promotion)  ─┼──→ Phase 5 (run_loop) → Phase 6 (CLI) → Phase 7 (MCP) → Phase 8 (E2E)
  │      └──→ Phase 2c (isolation)  ─┘         ↑
  ├──→ Phase 3a (CLI adapter) ──────────────────┘
  ├──→ Phase 3b (LLM wrapper) → Phase 4 (agents) ─┘
```

Phases 2a/2b/2c are parallel. Phases 3a/3b are parallel with each other and with Phase 1/2. Phase 4 can start once 3b is done.

**Critical path:** 0 → 1 → 2 → 5 → 6

**Earliest viable loop:** After Phase 5 — `optimize()` callable programmatically with mock agents.

---

## Risk Areas

1. **Patch proposer I/O** — must read source files and write proposed changes via LLM. Pydantic response model will contain file path/content pairs. Files may be large; needs context windowing.
2. **Commit message parsing** — structured format must parse reliably. Comprehensive test cases in Phase 1 (multi-line values, special characters, missing optional fields).
3. **Resume state derivation** — reconstructing iteration count, best experiment, stall counter from git log. Complex function, needs thorough testing.
4. **Cherry-pick with exclusions** for `clo apply` — git doesn't natively support this. Use `git diff` + `git apply` with path filtering, or cherry-pick then reset excluded paths.
5. **Worktree naming** — include run_id in worktree names so `cleanup_orphaned_worktrees` can distinguish current vs stale.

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

After Phase 7: verify MCP tools via FastMCP test client.
