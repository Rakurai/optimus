# ADR-0006: Role execution is a seam; adapters may swap runners per-role

## Status

Accepted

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

**Role execution is a seam.** A future `RoleRunner` interface will own
"given an instruction string, a dynamic prompt, a tool/skill set, a target
response shape, and per-iteration context, produce a parsed pydantic value."
Today's in-process behavior is the default implementation. Adapters may
override the runner per-role.

### Sketch (not yet implemented)

```python
class RoleRunner(Protocol):
    async def run_role(
        self,
        role: AgentRole,
        instructions: str,        # base prompt + adapter addendum, pre-merged
        dynamic_prompt: str,      # per-iteration content + trigger, pre-merged
        skills: Sequence[Skill],  # tools the role may use
        response_format: type[T], # pydantic shape to parse back
        run_ctx: RunContext,
    ) -> T: ...

class PlatformAdapter(Protocol):
    # ... existing methods ...
    def role_runner(self, role: AgentRole) -> RoleRunner: ...  # default: DefaultRoleRunner
```

`DefaultRoleRunner` wraps today's `agent_framework.Agent` construction.
`ClaudeCLIRoleRunner` (future) shells out to a CLI harness, maps the skill
set to `--allowed-tools` flags, and parses the JSON response against
`response_format`. `BasePlatformAdapter` returns `DefaultRoleRunner` for
every role.

### Boundary rules this seam imposes

- `RoleRunner` receives **strings**, not `ContextProvider` objects. Resolving
  the `CompositeContextProvider` into a final `dynamic_prompt: str` happens
  on the optimus side of the seam, before `run_role` is called.
- `Skill` closures (ADR-0004) cross the seam as `Sequence[Skill]`. Translating
  them into a CLI harness's tool-permission flags is the runner's job, not
  the executor's.
- `adapter.post_process(role, output)` runs **after** `RoleRunner.run_role`
  returns, so post-processing is independent of which runner produced the
  output. (#10 — the post_process hook at every emit point — composes with
  this seam without modification.)
- Inter-executor messages (`PlanResult`, `ProposerOutput`, `RunOutput`,
  `RouterOutput`, `EvalOutput`, `SuccessEvalOutput`, `FailureEvalOutput`,
  `RepairRequest`, `AbandonSignal`, `IterationOutput`) carry only plain
  dataclasses and pydantic models. No `agent_framework` types may leak
  into messages — that invariant is what lets a single role swap to a
  subprocess runner without rippling into the workflow graph.

### What this means for in-flight work

- **The five LLM roles** (`patch_proposer`, `experiment_planner`,
  `success_evaluator`, `failure_evaluator`, `memory_summarizer`) all run
  through the shared retry-with-Feedback state machine in
  `core/role_loop.py`. The proposer wraps that loop with two Check stages
  via `core/proposer_role_loop.py`; the others register `checks=()`.
  When the seam lands, every role collapses into it identically.
- **`agents/proposer_critic.py` is intentionally not a workflow role** —
  it is invoked by adapters from inside `adapter.proposer_check` as part
  of the proposer Role's Check stage. Its output is free prose, advisory,
  delivered verbatim as the proposer's next-attempt Feedback.
- **Do not introduce `RoleRunner` ahead of a second concrete runner.** One
  implementation is a hypothetical seam. The trigger to land it is "we are
  about to write `ClaudeCLIRoleRunner`," not "we have time."

### What this rules out

- Inventing a different agent-construction pattern in any new executor
  "because that role is special." All six roles share the same shape.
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
  `_original_func` + `patch("clo.llm.get_openai_client", …)` pattern keeps
  working — `DefaultRoleRunner` is the unit under that mock. Subprocess
  runners get their own tests at the runner-module level.
- **The `agents/*.py` wrappers become redundant** when the deepening
  lands. They survive until then because they're cheap; deleting them is
  part of the seam PR, not a separate change.
- **`docs/runner.PRD.md`** captures the design space we'll iterate on before
  picking up the work.
