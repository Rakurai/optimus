# ADR-0003: Executor-native testing via ._original_func

## Status

Superseded by ADR-0013. There are no executors; tests substitute at the SDK boundary with a loopback stub gateway or a fake client (`docs/architecture.md`, Layer Boundaries).

## Context

Each agent module currently exports two things:

1. `create_*_agent(deployment)` — returns an `agent_framework.Agent` with skills wired. Used nowhere.
2. `mock_*(...)` — returns a hardcoded response dataclass. Used by both `run_loop.py` and `workflow/executors.py`.

These don't share an interface. Toggling between them means changing imports in multiple files. The `create_*_agent()` functions are dead code — never called, never tested.

The PRD (§19, "Testing patterns") specifies:

```python
async def test_experiment_planner(patched_role_runner_client):
    msg = IterationInput(...)
    ctx = AsyncMock()
    await experiment_planner_executor._original_func(msg, ctx)
    ctx.send_message.assert_called_once()
```

The intended architecture is: executors ARE the test surface. You test them by calling `._original_func` with a mocked `WorkflowContext` and a patched LLM client. There is no separate mock layer.

The mock target is `clo.role_runner.get_openai_client` — the module that `DefaultRoleRunner` (the unit under the mock) calls into per Role attempt. The shared `tests/conftest.py` fixture patches this for every test that goes through a Role. The adapter-side `proposer_critic` continues to call through `clo.llm.classified_run` directly; tests that exercise the critic mock that path independently.

## Decision

1. **Delete all `mock_*` functions** from agent modules once executors use real agents.
2. **Executors call `create_*_agent()`** inside their body (or receive the agent via closure/config).
3. **Tests mock at the LLM boundary**: patch `clo.role_runner.get_openai_client` to return a mock that produces canned structured responses. The executor logic, skill wiring, role-loop state machine, and message flow are all exercised. (Adapter-critic-only tests patch `clo.llm.get_openai_client` instead, since the critic does not go through `DefaultRoleRunner`.)
4. **Integration tests** use the full workflow with patched LLM clients — testing the graph, message passing, and executor interactions end-to-end without real API calls.

### Test layers

- **Unit tests**: `._original_func` with mocked LLM client (`clo.role_runner.get_openai_client`). Same speed as a hand-written mock and actually exercises the executor code path, the role-loop state machine, and the runner's schema-retry plumbing.
- **Integration tests**: Full workflow graph with mocked LLM client (tests message flow between executors and adapter hooks).
- **E2E tests**: Real LLM calls (smoke tests, not CI).

### Executor structure (target state)

```python
@executor(id="experiment_planner")
async def experiment_planner_executor(
    msg: IterationInput, ctx: WorkflowContext[PlanResult | AbandonSignal]
) -> None:
    iteration_ctx = store_iteration_context(ctx, msg)
    skills = _build_analysis_skills(iteration_ctx)

    def build_agent(feedback: str) -> Agent:
        return create_experiment_planner_agent(
            iteration_ctx.policy.optimizer.deployment,
            skills,
            context_providers=[...],
        )

    outcome = await _run_role_with_schema_retry(
        build_agent=build_agent,
        trigger="Propose the next experiment.",
        response_format=ExperimentPlan,
        iteration_ctx=iteration_ctx,
        role_reason="planner_malformed",
    )
    if isinstance(outcome, AbandonSignal):
        await ctx.send_message(outcome)
        return
    await ctx.send_message(PlanResult(experiment_plan=outcome))
```

## Consequences

- **No `mock_*` agent functions.** The outer loop calls `run_iteration()`; the executors call `create_*_agent` and drive them through `core/role_loop.py`. There is no parallel mock layer to keep in sync.
- **Test speed**: Unit tests stay fast because the LLM client is mocked at the boundary. No actual API calls.
- **Single code path**: Production and test exercise the same executor code. No mock/real divergence risk.
- **agent_framework compatibility**: `._original_func` is the framework's intended test hook. No custom abstractions needed.
