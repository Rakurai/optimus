# CONTEXT

Glossary of canonical terms used across `clo` (the Closed-Loop Plugin Optimizer). Use these terms exactly; prefer them over synonyms in code, comments, ADRs, and PRDs.

## Role execution

**Role.** One of the five LLM-driven workflow positions: `patch_proposer`, `experiment_planner`, `success_evaluator`, `failure_evaluator`, `memory_summarizer`. Each Role has a fixed dynamic-prompt + response-shape contract.

**Role loop.** The framework-owned state machine in `core/role_loop.py`: invoke the runner for one attempt, run Check stages, on rejection splice Feedback prose into the next attempt's dynamic prompt. Owns Check retry, not schema retry.

**Check stage.** A callable that inspects a Role's output and returns either acceptance or a Feedback string. The proposer registers two: the framework-floor mechanical pre-check (non-suppressible) and `adapter.proposer_check`. Other Roles register `checks=()`.

**Check retry.** Re-invoking the Role after a Check stage rejected the prior attempt, with the rejection's Feedback prose spliced into the dynamic prompt. Budget: `policy.stop_conditions.proposer_check_retry_cap`. Burnout: `proposer_check_burnout`.

**Schema retry.** Re-invoking the underlying LLM call after its structured-output parse failed. Owned by the **Role runner**, not the framework. Burnout surfaces as a runner-raised `StructuredOutputError` the framework re-emits as `CLO-Abandoned: <role>_malformed`.

**Role runner.** The seam (per ADR-0006) that owns "given an instructions string, dynamic prompt, skill set, and response shape, produce a parsed pydantic value." Today's `DefaultRoleRunner` wraps `agent_framework.Agent`. A runner owns schema retry; the framework owns Check retry. Runners have no cost-reporting obligation — cost concerns live runner-side / adapter-side, not in the framework (see issue #37).

**Instructions vs dynamic prompt.** Two strings cross the role-runner seam. **Instructions** is the role's base prompt plus adapter addendum, pre-merged framework-side. **Dynamic prompt** is per-iteration content (resolved `ContextProvider` output) plus the trigger, pre-merged framework-side. Runners translate the split idiomatically — `agent_framework.Agent` takes `instructions=` at construction and dynamic prompt as the trigger; an Ollama runner maps to `messages[system]` + `messages[user]`; a Claude CLI runner maps to `--system-prompt` + the prompt body.

**Chain-start lifecycle.** Adapter-side resources that depend on chain configuration — composed Role prompts (skills.yaml resolution), Output transform prompt, **Role runner** instances — are constructed once at chain start and cached on the adapter instance for the chain's lifetime. Mid-chain edits to skill files, transform prompts, or runner config do not take effect until the next `clo optimize`. The framework calls `adapter.role_runner(role)` once per Role at chain start; the returned runner is cached.

**Runner context.** Runners receive `IterationContext` as their context argument, same as every other adapter hook (no narrower `RunContext` wrapper). Runners legitimately read `iteration_index` and `worktree_path` (for tracing and Shape-2 skill bridging); reading `history` / `manifest` / `policy` is a smell — it means the framework's dynamic-prompt rendering missed something the Role needs and is leaking framework state past the seam. The framework's Check-retry attempt number rides in `dynamic_prompt` as Feedback prose, not as `IterationContext` metadata.

## Skills

**Skill spec.** The framework-owned protocol that crosses the role-runner seam. Carries `name`, `description`, optional `input_schema`, and discriminates two execution shapes:

- **Optimus-executed skill** (Shape 1) — carries an `invoke(args)` callable. The runner exposes the skill to the harnessed model and bridges tool-call traffic back into optimus's process. Used for skills that read optimus-side state (worktree, manifest, chain history): `patch_validator`, `surface_reader`, `diff_reader`, comfy-opt's `comfy_workflow_inspector` / `comfy_goal_reader` / `comfy_eval_artifacts`.
- **Harness-executed skill** (Shape 2) — carries a `harness_alias: str` mapping to the harness's native tool name. The harness runs the tool itself; optimus never sees the call. Used for generic worktree access during proposer attempts (e.g. Claude Code's built-in `Read` / `Edit` / `Bash`).

A Skill spec is one shape or the other, never both.

`agent_framework.Skill` is one binding of an optimus-executed Skill spec; `DefaultRoleRunner` (in `src/clo/role_runner.py`) adapts between them.

**Harness alias.** A Shape-2 Skill spec's `harness_alias` is namespaced by harness (`"claude-code:Read"`, `"cursor:Read"`). Runners declare their `supported_harness_aliases: set[str]`. At chain start the framework reconciles each Role's declared skills against the assigned runner's supported aliases; Shape-2 skills whose alias is not supported are dropped, with a warning logged. Adapters declare skills naively; the framework filters per runner.

**Framework Shape-2 trust posture.** The framework is permissive on which harness aliases an adapter may declare for which Role — it does not maintain a per-Role allowlist of "dangerous" aliases. The actual security boundary is the per-iteration worktree (torn down after the iteration) plus `proposer_precheck`'s post-hoc surface-compliance floor. What a model does inside the worktree is bounded by the worktree's blast radius. Adapters that want narrower trust postures (comfy-opt does, per its PRD) declare narrow skill sets themselves; the framework does not police on their behalf.
