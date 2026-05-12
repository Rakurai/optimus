# ADR-0003: Executor-native testing via ._original_func

## Status

Accepted

## Context

Each agent module currently exports two things:

1. `create_*_agent(deployment)` — returns an `agent_framework.Agent` with skills wired. Used nowhere.
2. `mock_*(...)` — returns a hardcoded response dataclass. Used by both `run_loop.py` and `workflow/executors.py`.

These don't share an interface. Toggling between them means changing imports in multiple files. The `create_*_agent()` functions are dead code — never called, never tested.

The PRD (§19, "Testing patterns") specifies:

```python
async def test_failure_analyst():
    msg = IterationInput(...)
    ctx = AsyncMock()
    with patch("clo.agents.failure_analyst.get_openai_client", return_value=mock_client):
        await failure_analyst_executor._original_func(msg, ctx)
    ctx.send_message.assert_called_once()
```

The intended architecture is: executors ARE the test surface. You test them by calling `._original_func` with a mocked `WorkflowContext` and a patched LLM client. There is no separate mock layer.

## Decision

1. **Delete all `mock_*` functions** from agent modules once executors use real agents.
2. **Executors call `create_*_agent()`** inside their body (or receive the agent via closure/config).
3. **Tests mock at the LLM boundary**: patch `get_openai_client` to return a mock that produces canned structured responses. The executor logic, skill wiring, and message flow are all exercised.
4. **Integration tests** use the full workflow with patched LLM clients — testing the graph, message passing, and executor interactions end-to-end without real API calls.

### What the mock_* functions were doing

The mock functions served as deterministic stand-ins during early development. Their role is replaced by:

- **Unit tests**: `._original_func` with mocked LLM client (same speed, actually tests the executor code path).
- **Integration tests**: Full workflow graph with mocked LLM client (tests message flow between executors).
- **E2E tests**: Real LLM calls (smoke tests, not CI).

### Executor structure (target state)

```python
@executor(id="failure_analyst")
async def failure_analyst_executor(
    msg: IterationInput, ctx: WorkflowContext[AnalysisResult]
) -> None:
    agent = create_failure_analyst_agent(msg.policy.optimizer.deployment)
    result = await agent.run(build_failure_analyst_prompt(msg))
    analysis = FailureAnalysis.model_validate_json(result.content)
    await ctx.send_message(AnalysisResult(failure_analysis=analysis, input=msg))
```

## Consequences

- **Delete**: All `mock_analyze_failure`, `mock_plan_experiment`, `mock_propose_patch`, `mock_summarize_experiment` functions.
- **Delete**: Direct mock imports in `run_loop.py` (lines 126-129). The outer loop calls `run_iteration()` — it never touches agent logic.
- **Test speed**: Unit tests stay fast because the LLM client is mocked. No actual API calls.
- **Single code path**: Production and test exercise the same executor code. No mock/real divergence risk.
- **agent_framework compatibility**: `._original_func` is the framework's intended test hook. No custom abstractions needed.
