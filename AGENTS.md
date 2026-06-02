# AGENTS.md

Agent-facing entry point for this repository. Works with any coding agent (Claude, Copilot, Codex, Cursor, etc.).

## What This Is

`clo` (Closed-Loop Plugin Optimizer) — a CLI that autonomously optimizes LLM-based plugins via a closed experiment loop. Git commits are the only state store.

## Commands

```bash
uv sync --dev                                # install (editable)
make check                                   # lint + test (single validation command)
uv run pytest                                # tests only (no LLM calls)
uv run pytest -m smoke                       # real LLM calls, not run in CI
uv run ruff check src/ tests/ examples/      # lint only
uv run clo --help                            # CLI entry point
```

## Architecture

Full diagrams and data flow: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

### Optimization loop

`src/clo/core/run_loop.py:optimize()` drives the main loop. Each iteration is a branching workflow:

1. **Experiment Planner** proposes a hypothesis + target surfaces (runs at iteration start).
2. **Patch Proposer Role** runs the proposer agent in a bounded retry-with-Feedback loop. Inline within the same executor, the Role's **Check stage** runs the framework-floor mechanical pre-check (surface compliance + syntax) followed by `adapter.proposer_precheck` and `adapter.proposer_check` (the umbrella hook that typically wraps an adversarial critic LLM). Mechanical and critic objections share one retry budget (`policy.stop_conditions.proposer_check_retry_cap`).
3. **Runner** executes the plugin via `adapter.run()`, producing `RunnerOutput`.
4. **Result Router** calls `adapter.has_comparable_output()` to branch:
   - **Success path** → plugin evaluator (`adapter.evaluate()`) → **Success Evaluator** agent → commit with `CLO-Outcome: success`.
   - **Failure path** → **Failure Evaluator** agent decides:
     - `repair` → back to proposer (≤ `repair_attempts_cap`, same worktree). `FailureAnalysis` rides the typed `RepairRequest` edge directly to the proposer — there is no state-bag handoff.
     - `revise` → commit as negative result with `CLO-Outcome: revise`.
5. **Workflow yields a typed `IterationTerminal`** (`SuccessEvalOutput | FailureEvalOutput | AbandonSignal`) via `WorkflowContext.yield_output`. The run loop builds an `ExperimentRecord`, commits with the appropriate `CLO-Outcome` trailer (or writes an abandoned envelope), and threads the terminal into the next iteration's `IterationInput.prior_terminal`. Memory is planner-internal state per ADR-0008. The default planner's `RoleRunner` (`BasePlatformAdapter.role_runner("experiment_planner")`) projects `prior_terminal` into `lessons.md` / `failed_directions.md` as a deterministic pre-step before the LLM call.

Iterations that exhaust the proposer Check budget, the schema-retry budget of any LLM role, or the repair attempts cap emit an **Abandoned** marker commit. The body carries a typed discriminated-union `AbandonedEnvelope` (fenced JSON, codec in `core/abandon_envelope.py`); the trailer `CLO-Abandoned: <reason>` is preserved alongside for cheap routing. Abandoned iterations do not consume `max_iterations` slots; they bound separately under `max_abandoned_iterations`.

The pipeline is modeled as an async workflow graph in `src/clo/workflow/` using Microsoft Agent Framework (`@executor` + `WorkflowBuilder`). Executors pre-merge `instructions` (base prompt + adapter addendum) and `dynamic_prompt` (per-iteration content + trigger) framework-side, then drive a `RoleRunner` (resolved via `adapter.role_runner(role)` and cached at chain start) through `core/role_loop.py` — the shared retry-with-Feedback state machine. The proposer reuses that same loop, registering two Check stages — the framework-floor mechanical pre-check and `adapter.proposer_check` — directly in its executor. Schema retry lives runner-side; Check retry lives framework-side. Dynamic per-iteration context is injected through `IterationContextProvider`. Platform adapters contribute prompt addenda, per-role context providers, the proposer Check hooks, and (optionally) `RoleRunner` overrides via the `PlatformAdapter` protocol.

### Key design decisions

- **Git as state**: experiment history is reconstructed from commit messages via `get_experiment_log()` → `parse_commit_message()` in `experiment_history.py`. No mutable promotion state — `derive_best_experiment()` queries history at read time and filters abandoned commits out of selection.
- **`outcome: Literal["success", "revise", "abandoned"]`** on `ExperimentRecord`. Commits use `CLO-Outcome` trailers. Abandoned iterations also carry `CLO-Abandoned: <reason>` plus the structured envelope body.
- **Role primitive**: every LLM role (`experiment_planner`, `patch_proposer`, `success_evaluator`, `failure_evaluator`) goes through `core/role_loop.py:run_role_loop()` — the shared `agent + retry + (optional Check)` machine. Only the proposer registers Check stages (composed via `PROPOSER_SPEC.checks_builder`); the others register `checks=()` and only ever observe schema burnout.
- **`RoleSpec` + `drive_role`**: a declarative Role description (`models/role_spec.py`) plus a uniform driver (`core/role_spec.py`) that resolves the runner, builds skills + dynamic prompt, runs `run_role_loop`, and maps the outcome to `T | AbandonSignal` — except `schema_burnout="halt"`, which raises `RoleHalt`. Trivial executors (`experiment_planner`, `success_evaluator`) are thin shells over `run_role_executor(SPEC, msg, ctx, iteration_ctx)` (defined in `workflow/executors.py`); divergent executors (`patch_proposer`, `failure_evaluator`) call `drive_role` directly because they own workflow-state-aware routing on top of the Role's parsed value (proposer dispatches between `ProposerOutput` and `AbandonSignal`; failure_evaluator dispatches between `RepairRequest`, `FailureEvalOutput`, and an inline `RepairBurnoutPayload` when `repair_attempts_cap` is exhausted). Concrete specs live in `workflow/role_specs.py` — `PLANNER_SPEC` halts on schema burnout, `PROPOSER_SPEC` carries a `checks_builder` that closes the framework-floor mechanical pre-check and `adapter.proposer_check` over the iteration's plan plus a `check_burnout_envelope` that constructs `ProposerCheckBurnoutPayload`, `SUCCESS_EVAL_SPEC` and `FAILURE_EVAL_SPEC` abandon on burnout.
- **Halt vs abandon**: `RunResult.halt` is a discriminated union (`TransientHalt | RoleHalt | None`). Transient infrastructure burnout (`classified_run` exhausts retries) and Role schema burnout configured as `"halt"` (reserved for Roles with no upstream correction signal — the planner is the canonical example, ADR-0009) both exit with code 2 and a typed payload; neither consumes a `max_abandoned_iterations` slot. `max_abandoned_iterations` bounds recoverable model-output quality failures only.
- **Surface boundary enforcement**: `Policy.surface_constraints` + `Manifest.surface` define which files agents may read/write. The framework-floor mechanical pre-check (`core/proposer_precheck.py`) and the `patch_validator` skill both enforce this. Adapters layer on top via `proposer_precheck` / `proposer_check` and cannot suppress the framework floor.
- **Two agent-construction paths**: every workflow Role goes through `DefaultRoleRunner` in `src/clo/role_runner.py` (the `RoleRunner` seam from ADR-0006); the runner owns schema retry. `agents/factory.py:create_agent()` is the explicit non-Role agent factory used only by `proposer_critic` (intentionally not a workflow Role). The `agents/` package contains exactly four modules: `factory.py`, `proposer_critic.py`, `prompts.py` (dynamic-prompt builders), and `context.py`. Adapters with internal LLM calls that need the same schema-retry / transient-classification machinery but are *not* Roles use `clo.role_runner.typed_call` — the chain-level-free primitive that `DefaultRoleRunner.run_role` itself delegates to. Tests mock at the LLM boundary by patching `clo.role_runner.get_openai_client` (ADR-0003) and never make LLM calls.
- **Memory is planner-internal**: ADR-0008. The run loop threads `prior_terminal: IterationTerminal | None` through `IterationInput`. `BasePlatformAdapter.role_runner("experiment_planner")` returns a wrapper around `DefaultRoleRunner` that projects `prior_terminal` into the plugin's memory directory before the LLM call (success → `lessons.md`; revise / abandoned → `failed_directions.md`). External adapters that override `role_runner` for the planner own the memory write themselves; the framework holds no opinion about memory-file format. The next `commit_experiment` call captures the memory edits via `git add -A` so they ride along with the next experiment commit.
- **Externalized prompts**: system prompts live in `src/clo/prompts/*.md`, loaded via `importlib.resources`. Dynamic per-iteration content is injected via `IterationContextProvider` using `str.format_map()` on `*_user.md` templates.
- **Skills** (`src/clo/skills/`) use `agent_framework.Skill` + `@skill.script()`. They expose structured tool access (history, memory, file read/write, surface compliance, diff reading) to agents via `SkillsProvider`.
- **Failure classification at the LLM boundary**: `clo/llm.py` defines `TransientCallError` (network / 5xx / auth / content-filter) and `StructuredOutputError` (Pydantic / JSON parse / empty content). Every `agent.run` site goes through `classified_run()`, which retries transient errors with exponential backoff up to `policy.stop_conditions.transient_retry_cap` and re-raises malformed-output failures for the role's Feedback retry. Transient burnout halts the chain (exit code 2, structured stderr); it does not consume an abandoned slot. The proposer's adapter-side critic LLM is exempt from chain-halt — a transient there becomes Feedback prose to the next proposer attempt.

### Layer boundaries (enforced by `tests/test_layer_boundaries.py`)

| Layer | May import from | Must NOT import from |
|-------|----------------|---------------------|
| `models/` | stdlib, third-party only | any `clo.*` |
| `core/` | `models/`, `llm`, `role_runner` | `agents/`, `skills/`, `workflow/`, `cli/` |
| `adapters/` | `models/`, `role_runner` | `agents/`, `skills/`, `workflow/`, `cli/` |
| `skills/` | `models/`, `core/` | `agents/`, `workflow/`, `cli/` |
| `agents/` | `models/`, `core/`, `skills/`, `llm`, `role_runner` | `workflow/`, `cli/` |
| `role_runner` | `models/`, `core/`, `skills/`, `llm` | `agents/`, `workflow/`, `cli/` |
| `workflow/` | everything except `cli/` | `cli/` |
| `cli/` | anything | — |

### Plugin directory layout

The framework reads only `clo/manifest.json` and `clo/policy.yaml` directly; everything else under `clo/` is an adapter convention. The layout below is the **`CLISubprocessAdapter` plugin contract** (the framework's built-in adapter, used when `manifest.platform` is unset and what `clo scaffold` generates). External adapters define their own.

```
plugin-root/                 # CLISubprocessAdapter layout
├── clo/
│   ├── manifest.json    # Manifest schema
│   ├── policy.yaml      # Policy schema
│   ├── runner.py        # executes the plugin, emits RunnerOutput
│   ├── evaluator.py     # reads traces, emits EvaluationResult
│   └── memory/          # lessons.md, failed_directions.md
└── plugin/              # the actual plugin code
```

### Adapter layer (`src/clo/adapters/`)

- **`PlatformAdapter`** Protocol (`base.py`) — the seam between core/workflow and concrete platforms.
- **`BasePlatformAdapter`** (`base_adapter.py`) — abstract base concrete adapters subclass. Concrete no-op defaults for advisory hooks; `run` / `evaluate` / `scaffold_check` / `has_comparable_output` declared `@abstractmethod`.
- **`CLISubprocessAdapter`** (`cli_subprocess.py`) — built-in concrete adapter for the two-script plugin contract above. Owns subprocess plumbing for `run` / `evaluate` / `scaffold_check` directly. Resolved by default when `manifest.platform` is unset.
- **`registry.py`** — `load_adapter(manifest, policy)` resolves `manifest.platform`: `pkg.mod:Class` → explicit import; bare name → entry-point lookup in the `clo.platforms` group; unset → `CLISubprocessAdapter`. All CLI commands that need an adapter (`optimize`, `scaffold-check`, `evaluate`) go through this — never instantiate `CLISubprocessAdapter` directly.

## Conventions

- Python 3.12+, Ruff lint/format, line-length 100.
- `surface_constraints` in Policy is `SurfaceConstraints` — `allowed_ids` and `allowed_kinds`.
- Tests use `tests/conftest.py` fixtures for manifest/policy data. E2E tests use `examples/invoice-extractor/` as a real plugin.
- Tests never make LLM calls. Tests mock at `clo.role_runner.get_openai_client` via the shared `conftest.py` fixture (ADR-0003); `DefaultRoleRunner` is the unit under that mock.
- Memory files are committed to the experiment branch, not the working tree.
- The proposer's Check stage runs **inline** in `patch_proposer_executor`; do not introduce a peer validator executor or a `validator` agent role. `clo scaffold-check` runs the adapter's static plugin-scaffold check, which is distinct from the per-iteration Check stage.

## Further reading

- [Architecture & diagrams](docs/ARCHITECTURE.md)
- [Future work](docs/FUTURE.md)
- [ADRs](docs/adr/)
- [Best practices](docs/best-practices/)
