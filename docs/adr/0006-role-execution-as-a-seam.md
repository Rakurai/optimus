# ADR-0006: Role execution is a seam; adapters may swap runners per-role

## Status

Superseded by ADR-0013. There is no Role runner; the endpoint seam decides where each conversation's model calls go (`docs/architecture.md`, Seams).

## Context

Today, every agent executor in `src/clo/workflow/executors.py` constructs an
`agent_framework.Agent` inline:

1. Build skills (closures, per ADR-0004).
2. Ask the adapter for `prompt_fragment(role)` and `context_provider(role, …)`.
3. Compose into a `CompositeContextProvider`.
4. Call `create_<role>_agent(deployment, skills, context_providers, addendum)`.
5. `await agent.run(trigger, options={"response_format": SomePydanticModel})`.
6. `adapter.post_process(role, output)`.

Steps 1, 2, 3, 6 are role-aware seams already declared on `PlatformAdapter`.
Steps 4 and 5 are not — they hardcode `agent_framework.Agent.run(...)` as the
single way a role is executed. The six `src/clo/agents/{role}.py` wrappers
each restate "this role's base prompt + create_agent" with no behavior of
their own; they are passive describers of role identity, not behavior.

The PRD revision (`docs/revision.PRD.md`) is silent on this — it added the
addendum/provider/post_process seams but left role *execution* implicit.

We expect a near-future evolution where some agent roles — most plausibly
`experiment_planner` and `patch_proposer` — are delegated to an external
harnessed model (e.g. `claude -p "<prompt>" --allowed-tools …`) instead of
running through `agent_framework`. The optimizer is currently re-implementing
retry, output validation, and tool-permission ceremony that the harness
already provides; offloading whole roles to it is structurally cleaner than
deepening optimus's own harness.

We do not implement the harness in this ADR. We record the seam decision so
issues #8, #9, #10 — and the candidate-#1 deepening from the architecture
review — do not entrench the assumption that every role runs in-process.

## Decision

**Role execution is a seam.** The `RoleRunner` interface owns "given an
instruction string, a dynamic prompt, a tool/skill set, a target response
shape, and per-iteration context, produce a parsed pydantic value." The
in-process `DefaultRoleRunner` (wrapping `agent_framework.Agent`) is the
default implementation. Adapters may override the runner per-role.

### Shape

```python
class SkillSpec(Protocol):
    """Framework-owned skill protocol that crosses the runner seam.

    A spec is exactly one of:
      - Shape 1 (optimus-executed): carries ``invoke``; the runner bridges
        harness tool-call traffic back into optimus's process.
      - Shape 2 (harness-executed): carries ``harness_alias`` (e.g.
        ``"claude-code:Read"``); the harness runs the tool itself.
    """
    name: str
    description: str
    input_schema: dict[str, Any] | None
    invoke: Callable[..., Any] | None         # set iff Shape 1
    harness_alias: str | None                 # set iff Shape 2

class RoleRunner(Protocol):
    supported_harness_aliases: set[str]       # for chain-start reconciliation

    async def run_role(
        self,
        instructions: str,        # base prompt + adapter addendum, pre-merged
        dynamic_prompt: str,      # per-iteration content + trigger, pre-merged
        skills: Sequence[SkillSpec],
        response_format: type[T], # pydantic shape to parse back
        ctx: IterationContext,
    ) -> T: ...

class PlatformAdapter(Protocol):
    # ... existing methods ...
    def role_runner(self, role: AgentRole) -> RoleRunner: ...  # default: DefaultRoleRunner
```

`DefaultRoleRunner` wraps today's `agent_framework.Agent` construction and
adapts `SkillSpec` to `agent_framework.Skill` internally. `ClaudeCLIRoleRunner`
(future) shells out to a CLI harness, declares `claude-code:*` aliases as
supported, bridges Shape-1 specs as harness tools, and parses the JSON
response against `response_format`. `BasePlatformAdapter` returns
`DefaultRoleRunner` for every role.

### Boundary rules this seam imposes

- **Two strings cross, not objects.** Resolving the `CompositeContextProvider`
  into a final `dynamic_prompt: str` happens on the optimus side of the seam,
  before `run_role` is called. The framework hands the runner two strings —
  `instructions` (system/base + adapter addendum) and `dynamic_prompt`
  (per-iteration content + trigger) — and the runner translates the split
  idiomatically (`Agent(instructions=...)` + trigger; Ollama
  `messages[system]` + `messages[user]`; Claude CLI `--system-prompt` + body).
- **Skills cross as `SkillSpec`, not `agent_framework.Skill`.** The framework
  owns the protocol so non-`agent_framework` runners aren't forced to import it.
  See [GLOSSARY.md § Skills](../GLOSSARY.md) for the Shape 1 / Shape 2 split
  and the namespaced `harness_alias` convention.
- **Runners receive `IterationContext`, not a narrower wrapper.** Same context
  type every other adapter hook receives. Runners legitimately read
  `iteration_index` and `worktree_path` (for tracing and Shape-2 bridging);
  reading `history` / `manifest` / `policy` is a smell — it means
  dynamic-prompt rendering missed something the Role needs.
- **Retry locus is split.** The framework owns **Check retry** in
  `core/role_loop.py` — calling the runner once per attempt and splicing
  Feedback into the next attempt's `dynamic_prompt`. The runner owns **schema
  retry** for `response_format` — its own bounded loop around the underlying
  LLM call. Runners surface schema-retry exhaustion by raising the framework's
  `StructuredOutputError`; the framework re-emits as `CLO-Abandoned: <role>_malformed`.
  Runners must use the framework's `TransientCallError` / `StructuredOutputError`
  types — they don't invent new error classes — so the abandon-reason
  vocabulary stays uniform across runners.
- **Runner cost reporting is out of scope.** The framework no longer carries
  cost tracking (issue #37); runners and adapters handle their own cost
  observability in whatever shape suits the execution medium.
- **Chain-start lifecycle.** The framework calls `adapter.role_runner(role)`
  once per Role at chain start; the returned runner is cached on the adapter
  for the chain's lifetime. Mid-chain runner-config edits do not take effect
  until the next `clo optimize`. Same lifecycle as composed Role prompts and
  the Output transform prompt.
- **Skill reconciliation is framework-side.** At chain start, after
  `adapter.role_runner(role)` is resolved, the framework filters that Role's
  declared skills against the runner's `supported_harness_aliases`. Shape-2
  skills whose alias is unsupported are dropped with a warning; Shape-1 skills
  always cross. Adapters declare skills naively; the framework reconciles
  per runner.
- **Trust posture is permissive.** The framework does not maintain a per-Role
  allowlist of "dangerous" harness aliases. The security boundary is the
  per-iteration worktree (torn down after the iteration) plus
  `proposer_precheck`'s post-hoc surface-compliance floor. Adapters that want
  narrower trust postures declare narrow skill sets themselves.
- **`adapter.post_process(role, output)` runs after `RoleRunner.run_role`
  returns**, so post-processing is independent of which runner produced the
  output. (#10 — the post_process hook at every emit point — composes with
  this seam without modification.)
- **Inter-executor messages carry only plain dataclasses and pydantic models**
  (`PlanResult`, `ProposerOutput`, `RunOutput`, `RouterOutput`, `EvalOutput`,
  `SuccessEvalOutput`, `FailureEvalOutput`, `RepairRequest`, `AbandonSignal`).
  No `agent_framework` types may leak into messages — that invariant is what
  lets a single role swap to a subprocess runner without rippling into the
  workflow graph.

### What this means for in-flight work

- **The four LLM roles** (`experiment_planner`, `patch_proposer`,
  `success_evaluator`, `failure_evaluator`) all run through the shared
  retry-with-Feedback state machine in `core/role_loop.py`, which calls
  `runner.run_role(...)` per attempt. The proposer registers two Check
  stages — the framework-floor mechanical pre-check and
  `adapter.proposer_check` — directly at its executor's `run_role_loop`
  call site; the others register `checks=()`.
- **`agents/proposer_critic.py` is intentionally not a workflow role** —
  it is invoked by adapters from inside `adapter.proposer_check` as part
  of the proposer Role's Check stage. Its output is free prose, advisory,
  delivered verbatim as the proposer's next-attempt Feedback. It
  constructs through `agents/factory.py:_build_agent` directly rather
  than through a `RoleRunner` — two parallel agent-construction paths
  persist post-seam by design (runner-mediated for Roles, `_build_agent`
  for the adapter critic).

### What this rules out

- Inventing a different agent-construction pattern in any new executor
  "because that role is special." All four roles share the same shape.
- Leaking `agent_framework.Agent`, `ContextProvider`, or `SkillsProvider`
  types into inter-executor messages.
- Adding role-execution policy (retry, output reparse, timeout) anywhere
  except the runner. Today's executors do not retry on parse failure; the
  default runner can grow that, but the executor stays free of it.

## Consequences

- **Locality of role execution.** The "how a role runs" knowledge concentrates
  in `RoleRunner` implementations. Executors describe role *intent* (what
  prompt, what response shape) and react to results.
- **Adapter capability grows in one place.** Plugin authors who want to
  delegate `experiment_planner` to a CLI harness register a single
  `role_runner` override on their adapter. They do not edit optimus.
- **Test surface unchanged for in-process roles.** ADR-0003's
  `_original_func` pattern keeps working; the mock target moved to
  `clo.role_runner.get_openai_client` (the module `DefaultRoleRunner`
  calls into) and is patched via a shared `tests/conftest.py` fixture.
  Subprocess runners get their own tests at the runner-module level.
- **`agents/*.py` is no longer a per-Role wrapper layer.** Only
  `factory.py`, `proposer_critic.py`, `prompts.py`, and `context.py`
  remain — see [architecture.md § Agents](../architecture.md).
- **`docs/runner.PRD.md`** captured the design space; the seam now lives
  in `src/clo/role_runner.py`.
