# Graph Workflows

## What It Is

A **Graph Workflow** is a directed graph where each node (called an **Executor**) processes a typed message and emits new messages routed along **edges**. The framework manages execution order, parallelism, state, and observability. You declare the graph structure explicitly using `WorkflowBuilder`, then the runtime handles the rest.

Think of it like a flowchart that actually runs — each box is a function, each arrow has rules for when it fires, and the whole thing is observable with OpenTelemetry.

### What it does

- **Explicit directed-graph execution** — Nodes and edges are declared, not buried in code.
- **Typed message passing** — Executors receive and emit dataclass messages; the framework routes them.
- **Parallel fan-out** — One node can fire multiple downstream nodes simultaneously.
- **Fan-in aggregation** — Wait for N parallel branches to complete before continuing.
- **Conditional routing** — Edges fire only when a condition function returns `True`.
- **Switch-case and multi-select edge groups** — Route to exactly one or many targets based on message content.
- **Human-in-the-loop** — `ctx.request_info()` pauses execution; `@response_handler` resumes it.
- **Checkpointing** — `InMemoryCheckpointStorage`, `FileCheckpointStorage`, or `CosmosCheckpointStorage`.
- **Observability** — `enable_instrumentation()` emits OpenTelemetry spans for every executor, edge, and message.
- **Visualization** — `WorkflowViz` exports the graph as Mermaid, DOT, SVG, or PNG.
- **Declarative option** — Define graphs in YAML with `agent-framework-declarative`.

### What it cannot do

- **Not simple to write** — More boilerplate than a functional workflow for linear 3-step pipelines.
- **No implicit control flow** — You cannot use `if/else` to route; you must declare edges with condition functions.
- **No dynamic graph modification** — The graph structure is fixed at build time. You cannot add/remove nodes mid-run.
- **No cross-workflow communication** — One workflow cannot natively call into another (compose manually).
- **Steeper learning curve** — Requires understanding executors, edges, message types, and context simultaneously.

### When to use it

| Use Graph Workflows when… | Use Functional Workflows instead when… |
|---------------------------|----------------------------------------|
| You need parallel fan-out and fan-in | Your pipeline is linear |
| You want the framework to enforce routing rules | Simple `if/else` branching is enough |
| You have 5+ nodes with interdependencies | You have 3–5 sequential steps |
| You need per-node OpenTelemetry spans | Basic logging suffices |
| You need a visualizable graph (Mermaid/DOT) | You don't need diagrams |
| You're modeling a real-world process (legal, clinical, manufacturing) | You're doing a one-off data transform |

---

This guide documents how to build a graph-based workflow using the Microsoft Agent Framework (Python) with full observability, evaluation, checkpointing, and visualization support.

## Reference Documentation

| Topic | Link |
|-------|------|
| Workflows overview | <https://learn.microsoft.com/en-us/agent-framework/workflows/?pivots=programming-language-python> |
| Executors | <https://learn.microsoft.com/en-us/agent-framework/workflows/executors?pivots=programming-language-python> |
| Edges | <https://learn.microsoft.com/en-us/agent-framework/workflows/edges?pivots=programming-language-python> |
| Events | <https://learn.microsoft.com/en-us/agent-framework/workflows/events?pivots=programming-language-python> |
| Agents in workflows | <https://learn.microsoft.com/en-us/agent-framework/workflows/agents-in-workflows?pivots=programming-language-python> |
| Human-in-the-loop | <https://learn.microsoft.com/en-us/agent-framework/workflows/human-in-the-loop?pivots=programming-language-python> |
| State management | <https://learn.microsoft.com/en-us/agent-framework/workflows/state?pivots=programming-language-python> |
| Checkpoints | <https://learn.microsoft.com/en-us/agent-framework/workflows/checkpoints?tabs=py-ckpt-inmemory&pivots=programming-language-python> |
| Declarative (YAML) | <https://learn.microsoft.com/en-us/agent-framework/workflows/declarative?pivots=programming-language-python> |
| Observability | <https://learn.microsoft.com/en-us/agent-framework/workflows/observability?pivots=programming-language-python> |
| Using workflows as agents | <https://learn.microsoft.com/en-us/agent-framework/workflows/as-agents?pivots=programming-language-python> |
| Visualization | <https://learn.microsoft.com/en-us/agent-framework/workflows/visualization?pivots=programming-language-python> |
| GitHub samples | <https://github.com/microsoft/agent-framework/tree/main/python/samples/03-workflows> |

---

## Architecture: Graph Workflow Concepts

A graph workflow is a **directed graph** where:

- **Executors** are nodes that process typed messages
- **Edges** are connections between nodes that route messages (optionally with conditions)
- **Supersteps** execute all triggered executors in parallel, then synchronize before advancing

```text
┌──────────────┐         ┌──────────────────┐        ┌─────────────────┐
│  Start       │──edge──▶│  Process         │──edge──▶│  Output         │
│  Executor    │         │  Executor        │         │  Executor       │
└──────────────┘         └──────────────────┘        └─────────────────┘
                                │
                                │ conditional edge
                                ▼
                         ┌──────────────────┐
                         │  Alt Handler     │
                         └──────────────────┘
```

---

## Step 1: Define Executors

Executors are the processing units. They inherit from `Executor` or use the `@executor` decorator.

```python
from agent_framework import WorkflowContext, executor

@executor(id="my_processor")
async def my_processor(message: str, ctx: WorkflowContext[str]) -> None:
    """Process input and forward to the next node."""
    result = message.upper()
    await ctx.send_message(result)
```

For terminal nodes that produce workflow output:

```python
from typing_extensions import Never

@executor(id="output_node")
async def output_node(message: str, ctx: WorkflowContext[Never, str]) -> None:
    """Yield final output to the caller."""
    await ctx.yield_output(f"Final: {message}")
```

### Class-based executors

```python
from agent_framework import Executor, WorkflowContext, handler

class ValidatorExecutor(Executor):
    @handler
    async def handle(self, data: dict, ctx: WorkflowContext[dict]) -> None:
        if data["amount"] > 0:
            await ctx.send_message(data)
```

---

## Step 2: Define Edges and Build the Graph

Use `WorkflowBuilder` to wire executors together with edges.

```python
from agent_framework import WorkflowBuilder

workflow = (
    WorkflowBuilder(start_executor=parse_executor)
    .add_edge(parse_executor, validate_executor)
    .add_edge(validate_executor, approve_executor, condition=is_valid)
    .add_edge(validate_executor, deny_executor, condition=is_invalid)
    .build()
)
```

### Edge types

| Type | Method | Use case |
|------|--------|----------|
| Direct | `add_edge(a, b)` | Linear pipelines |
| Conditional | `add_edge(a, b, condition=fn)` | Binary routing |
| Switch-case | `add_switch_case_edge_group(source, [Case(...), Default(...)])` | Multi-branch |
| Multi-selection | `add_multi_selection_edge_group(source, targets, selection_func=fn)` | Fan-out |
| Fan-in | `add_fan_in_edge([a, b, c], aggregator)` | Aggregation |

### Condition functions

```python
from typing import Any

def is_valid(message: Any) -> bool:
    return isinstance(message, ValidationResult) and message.valid
```

---

## Step 3: Integrate AI Agents

Wrap agents as executors using `AgentExecutor`:

```python
from agent_framework import AgentExecutor
from agent_framework.foundry import FoundryChatClient
from azure.identity import AzureCliCredential

client = FoundryChatClient(
    project_endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"],
    model=os.environ["FOUNDRY_MODEL"],
    credential=AzureCliCredential(),
)

writer_agent = AgentExecutor(
    client.as_agent(
        name="Writer",
        instructions="You are an excellent writer.",
    ),
    id="writer_agent",
)

workflow = WorkflowBuilder(start_executor=writer_agent).add_edge(writer_agent, reviewer_agent).build()
```

---

## Step 4: State Management

Executors share state via `ctx.set_state()` / `ctx.get_state()`:

```python
@executor(id="store_data")
async def store_data(input_text: str, ctx: WorkflowContext[str]) -> None:
    ctx.set_state("original_input", input_text)
    await ctx.send_message(input_text)

@executor(id="use_data")
async def use_data(processed: str, ctx: WorkflowContext[Never, str]) -> None:
    original = ctx.get_state("original_input")
    await ctx.yield_output(f"Original: {original}, Processed: {processed}")
```

### State isolation

Create fresh workflow instances per request to avoid shared mutable state:

```python
def create_workflow():
    processor = MyProcessor()
    output = MyOutput()
    return WorkflowBuilder(start_executor=processor).add_edge(processor, output).build()
```

---

## Step 5: Human-in-the-Loop (HITL)

Executors can pause and request external input using `ctx.request_info()`:

```python
from agent_framework import Executor, WorkflowContext, handler, response_handler
from dataclasses import dataclass

@dataclass
class ApprovalRequest:
    reason: str

class ReviewExecutor(Executor):
    @handler
    async def handle(self, data: dict, ctx: WorkflowContext[dict, str]) -> None:
        if data["amount"] > 100:
            await ctx.request_info(
                request_data=ApprovalRequest(reason="Over budget"),
                response_type=bool,
            )
        else:
            await ctx.yield_output("Auto-approved")

    @response_handler
    async def on_response(self, original_request: ApprovalRequest, response: bool, ctx: WorkflowContext[dict, str]) -> None:
        if response:
            await ctx.yield_output("Manager approved")
        else:
            await ctx.yield_output("Manager denied")
```

### Processing HITL events

```python
stream = workflow.run(input_data, stream=True)
async for event in stream:
    if event.type == "request_info":
        # Collect human response
        responses = {event.request_id: True}  # approved

# Resume with responses
stream = workflow.run(stream=True, responses=responses)
```

---

## Step 6: Checkpointing

Enable fault-tolerant, resumable workflows with checkpoint storage.

### Storage options

| Provider | Package | Durability | Use case |
|----------|---------|-----------|----------|
| `InMemoryCheckpointStorage` | `agent-framework` | In-process only | Tests, demos |
| `FileCheckpointStorage` | `agent-framework` | Local disk | Local dev |
| `CosmosCheckpointStorage` | `agent-framework-azure-cosmos` | Azure Cosmos DB | Production |

### Usage

```python
from agent_framework import InMemoryCheckpointStorage, WorkflowBuilder

checkpoint_storage = InMemoryCheckpointStorage()

workflow = (
    WorkflowBuilder(start_executor=start, checkpoint_storage=checkpoint_storage)
    .add_edge(start, process)
    .add_edge(process, output)
    .build()
)

# Run workflow
async for event in workflow.run(input_data, stream=True):
    pass

# List checkpoints
checkpoints = await checkpoint_storage.list_checkpoints(workflow_name=workflow.name)

# Resume from a checkpoint
async for event in workflow.run(checkpoint_id=checkpoints[-1].checkpoint_id, stream=True):
    pass
```

### Saving executor state

```python
class StatefulExecutor(Executor):
    def __init__(self):
        super().__init__(id="stateful")
        self._history = []

    @handler
    async def handle(self, msg: str, ctx: WorkflowContext[str]) -> None:
        self._history.append(msg)
        await ctx.send_message(msg)

    async def on_checkpoint_save(self) -> dict:
        return {"history": self._history}

    async def on_checkpoint_restore(self, state: dict) -> None:
        self._history = state.get("history", [])
```

---

## Step 7: Events and Observability

### Built-in event types

```python
# Workflow lifecycle
"started"              # Workflow execution begins
"status"               # State changed
"output"               # Produces output
"failed"               # Terminated with error

# Executor events
"executor_invoked"     # Executor starts processing
"executor_completed"   # Executor finishes
"executor_failed"      # Executor error

# Superstep events
"superstep_started"    # Superstep begins
"superstep_completed"  # Superstep completes

# HITL
"request_info"         # External input needed
```

### Consuming events (streaming)

```python
async for event in workflow.run(input_data, stream=True):
    if event.type == "executor_invoked":
        print(f"Starting: {event.executor_id}")
    elif event.type == "executor_completed":
        print(f"Completed: {event.executor_id}")
    elif event.type == "output":
        print(f"Result: {event.data}")
```

### Custom events

```python
from agent_framework import WorkflowEvent

@executor(id="metrics_emitter")
async def metrics_emitter(msg: str, ctx: WorkflowContext[str]) -> None:
    await ctx.add_event(WorkflowEvent(type="metrics", data={"latency_ms": 42}))
    await ctx.send_message(msg)
```

### OpenTelemetry integration

The framework emits spans compatible with OpenTelemetry:

| Span | Description |
|------|-------------|
| `workflow.build` | Workflow graph construction |
| `workflow.run` | Full workflow execution |
| `executor.process {id}` | Individual executor processing |
| `edge_group.process {type}` | Edge routing decisions |
| `message.send` | Message between executors |

Enable instrumentation:

```python
from agent_framework import enable_instrumentation, configure_otel_providers

enable_instrumentation()
configure_otel_providers()  # Sets up trace/metric/log exporters
```

---

## Step 8: Visualization

Generate visual diagrams of your workflow graph:

```python
from agent_framework import WorkflowViz

viz = WorkflowViz(workflow)

# Mermaid diagram (paste into GitHub markdown or mermaid.live)
print(viz.to_mermaid())

# Graphviz DOT format
print(viz.to_digraph())

# Export to image files (requires graphviz package)
viz.save_svg("workflow.svg")
viz.save_png("workflow.png")
```

Install graphviz for image export:

```bash
pip install graphviz>=0.20.0
brew install graphviz  # macOS
```

---

## Step 9: Using Workflows as Agents

Wrap any workflow as an agent-compatible object:

```python
workflow_agent = workflow.as_agent(name="ExpenseAgent")

# Use like any other agent
response = await workflow_agent.run("Process my $50 lunch expense")
print(response.text)

# Streaming
async for update in workflow_agent.run("Validate expense", stream=True):
    if update.text:
        print(update.text, end="", flush=True)
```

---

## Step 10: Declarative Workflows (YAML)

For non-developers or rapidly-changing flows, define workflows in YAML:

```yaml
name: expense-validation
description: Validate and route expense reports

inputs:
  amount:
    type: number
    description: Expense amount
  category:
    type: string
    description: Expense category

actions:
  - kind: InvokeFunctionTool
    id: validate
    functionName: validate_expense
    arguments:
      amount: =Workflow.Inputs.amount
      category: =Workflow.Inputs.category
    output:
      result: Local.validation

  - kind: If
    condition: =Local.validation.valid
    then:
      - kind: SendActivity
        activity:
          text: =Concat("Approved: ", Local.validation.reason)
    else:
      - kind: SendActivity
        activity:
          text: =Concat("Denied: ", Local.validation.reason)
```

Load and run:

```python
from agent_framework.declarative import WorkflowFactory

factory = WorkflowFactory().register_tool("validate_expense", validate_expense)
workflow = factory.create_workflow_from_yaml_path("expense-validation.yaml")
result = await workflow.run({"amount": 45, "category": "dinner"})
```

Install:

```bash
pip install agent-framework-declarative --pre
```

---

## End-to-End Example: Expense Workflow with Eval and Observability

This ties together all concepts into a production-ready pattern:

```python
import asyncio
import os
from agent_framework import (
    InMemoryCheckpointStorage,
    WorkflowBuilder,
    WorkflowViz,
    WorkflowEvent,
    enable_instrumentation,
    configure_otel_providers,
)
from executors import (
    parse_expense_executor,
    validate_expense_executor,
    approve_expense_executor,
    deny_expense_executor,
    is_valid,
    is_invalid,
)

# --- 1. Enable observability ---
enable_instrumentation()
configure_otel_providers()

# --- 2. Set up checkpointing ---
checkpoint_storage = InMemoryCheckpointStorage()

# --- 3. Build the graph ---
workflow = (
    WorkflowBuilder(start_executor=parse_expense_executor, checkpoint_storage=checkpoint_storage)
    .add_edge(parse_expense_executor, validate_expense_executor)
    .add_edge(validate_expense_executor, approve_expense_executor, condition=is_valid)
    .add_edge(validate_expense_executor, deny_expense_executor, condition=is_invalid)
    .build()
)

# --- 4. Visualize ---
viz = WorkflowViz(workflow)
print(viz.to_mermaid())

# --- 5. Run with streaming events (eval / observability) ---
async def run_with_eval(input_text: str) -> dict:
    metrics = {"executor_count": 0, "events": []}

    async for event in workflow.run(input_text, stream=True):
        metrics["events"].append({"type": event.type, "data": str(event.data)})

        if event.type == "executor_invoked":
            metrics["executor_count"] += 1
            print(f"  [TRACE] Executor invoked: {event.executor_id}")

        elif event.type == "executor_completed":
            print(f"  [TRACE] Executor completed: {event.executor_id}")

        elif event.type == "output":
            metrics["output"] = event.data
            print(f"  [OUTPUT] {event.data}")

    return metrics

# --- 6. Evaluate results ---
async def main():
    test_cases = [
        ("$15 lunch", True),
        ("$45 dinner", False),
        ("$250 lodging", False),
        ("$180 transport", True),
    ]

    results = []
    for input_text, expected_valid in test_cases:
        print(f"\n{'='*50}")
        print(f"INPUT: {input_text} (expect: {'APPROVED' if expected_valid else 'DENIED'})")
        metrics = await run_with_eval(input_text)

        # Simple eval: check output matches expectation
        output = metrics.get("output", "")
        actual_status = "APPROVED" if "APPROVED" in output else "DENIED"
        passed = (actual_status == "APPROVED") == expected_valid

        results.append({"input": input_text, "passed": passed, "status": actual_status})
        print(f"  [EVAL] {'PASS' if passed else 'FAIL'}")

    # Summary
    print(f"\n{'='*50}")
    print(f"EVAL SUMMARY: {sum(r['passed'] for r in results)}/{len(results)} passed")

    # List checkpoints
    checkpoints = await checkpoint_storage.list_checkpoints(workflow_name=workflow.name)
    print(f"CHECKPOINTS: {len(checkpoints)} saved")

if __name__ == "__main__":
    asyncio.run(main())
```

---

## Project Structure

```text
src/graph_workflows/
├── __init__.py
├── main.py               # Basic demo (existing)
├── executors.py           # Executor definitions + conditions (existing)
├── main_full.py           # End-to-end with eval + observability (create from example above)
└── README.md              # This file
```

## Running

```bash
# Install dependencies
pip install agent-framework[azure] graphviz>=0.20.0

# Basic demo (no Azure credentials needed)
cd src/graph_workflows && python main.py

# Full demo with observability
cd src/graph_workflows && python main_full.py
```
