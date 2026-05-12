---
description: Writing agentic graph workflows with Microsoft Agent Framework (agent_framework). Covers setup, executor authoring, YAML manifests, testing, skills, and deployment.
---

# Agent Framework Graph Workflows

## Package & Environment

```toml
# pyproject.toml
[project]
requires-python = ">=3.11,<3.14"
dependencies = [
    "agent-framework==1.2.1",
    "azure-identity",
    "azure-ai-projects",
    "openai",
    "python-dotenv",
]

[tool.pytest.ini_options]
asyncio_mode = "auto"
pythonpath = ["src"]
```

Install: `uv sync` (or `pip install -e .`).

---

## Core Concepts

| Concept | Role |
|---------|------|
| **Executor** | An async function decorated with `@executor(id="...")`. Receives a typed message, does work, emits the next message. |
| **Message** | A `@dataclass` that flows between executors. One input type, one output type per executor. |
| **WorkflowBuilder** | Constructs the DAG: `start_executor`, then `add_edge(source, target, condition=...)`. Call `.build()` to get a runnable `Workflow`. |
| **WorkflowContext** | Injected into every executor as `ctx`. Call `ctx.send_message(msg)` for intermediate nodes or `ctx.yield_output(result)` for terminal nodes. |
| **Skill** | A code-defined tool bundle (name, description, content, scripts) that an Agent can invoke. |
| **SkillsProvider** | Wraps a list of Skills into a `context_providers` entry for an Agent. |
| **Agent** | An LLM + instructions + skills. Created via `OpenAIChatCompletionClient.as_agent(...)`. |

---

## Writing Executors

```python
from dataclasses import dataclass, field
from agent_framework import WorkflowContext, executor


@dataclass
class InputMsg:
    text: str

@dataclass
class OutputMsg:
    result: dict = field(default_factory=dict)


@executor(id="my_node")
async def my_node(msg: InputMsg, ctx: WorkflowContext[OutputMsg]) -> None:
    """Transform input into output."""
    output = OutputMsg(result={"processed": msg.text})
    await ctx.send_message(output)  # intermediate node
    # OR: await ctx.yield_output(output)  # terminal node
```

### Rules

- The `id` in `@executor(id=...)` **must** match the node ID in `workflow.yaml`.
- One type in, one type out. The type annotation on `ctx` declares the output type.
- Executors are `async`. All I/O should be awaitable or wrapped.
- Keep executors pure where possible — side effects (file writes, API calls) should be obvious.
- For LLM calls, inject the client via a utility function so tests can mock it at one point.

---

## YAML Workflow Manifest

```yaml
name: my_workflow
description: What this workflow does
start: first_node

nodes:
  first_node:
    file: executors.py          # relative to package dir
    function: my_first_executor
    input: InputMsg
    output: MiddleMsg
    description: What this node does

  second_node:
    file: executors.py
    function: my_second_executor
    input: MiddleMsg
    output: FinalOutput
    description: What this node does

edges:
  - from: first_node
    to: second_node
    # optional condition:
    condition:
      type: env_check
      variable: SOME_ENV_VAR
      expect: set   # or "unset"
```

### Condition types

| Type | Fields | Behavior |
|------|--------|----------|
| `env_check` | `variable`, `expect` (`set`/`unset`) | Routes based on whether an env var is present |
| `custom` | `function` (dotted import path relative to package) | Calls a `(message) -> bool` function |
| *(omit)* | — | Unconditional edge |

Use mutually-exclusive conditions for branching (e.g., env_check `set` + env_check `unset` on same var).

---

## Assembly (YAML → Runnable Graph)

```python
from agent_framework import InMemoryCheckpointStorage, WorkflowBuilder
import importlib, yaml

def load_workflow(yaml_path):
    with open(yaml_path) as f:
        spec = yaml.safe_load(f)

    executors = {}
    for node_id, node in spec["nodes"].items():
        module_name = node["file"].removesuffix(".py").replace("/", ".")
        mod = importlib.import_module(f".{module_name}", package=__package__)
        executors[node_id] = getattr(mod, node["function"])

    builder = WorkflowBuilder(
        start_executor=executors[spec["start"]],
        checkpoint_storage=InMemoryCheckpointStorage(),
    )

    for edge in spec["edges"]:
        condition = _resolve_condition(edge.get("condition"))
        if condition:
            builder.add_edge(executors[edge["from"]], executors[edge["to"]], condition=condition)
        else:
            builder.add_edge(executors[edge["from"]], executors[edge["to"]])

    return builder.build()
```

### Running

```python
async for event in workflow.run(input_msg, stream=True):
    if event.type == "executor_invoked":
        print(f"  → {event.executor_id}")
    elif event.type == "output":
        result = event.data
```

---

## Writing Skills (Code-Defined)

```python
from agent_framework import Skill

my_skill = Skill(
    name="my-skill",
    description="Short description for the agent to decide when to use it.",
    content="""\
Longer instructions in markdown. Explain scripts, rules, expected workflow.
""",
)

@my_skill.script(name="do_thing", description="What this script does")
def do_thing(arg1: str, arg2: int = 5) -> str:
    """Docstring becomes the parameter documentation for the agent."""
    # implementation
    return "result string shown to the agent"
```

### Skill design principles

- Scripts return **strings** (the agent reads them as tool output).
- Keep scripts deterministic and fast — the agent calls them in a loop.
- Separate read-only skills from write skills for safety.
- Bundle related scripts into one skill (e.g., all YAML edits in `manifest-editor`).

---

## Creating an Agent with Skills

```python
from agent_framework import SkillsProvider
from azure.identity import DefaultAzureCredential
from openai_chat_completion_client import OpenAIChatCompletionClient

skills_provider = SkillsProvider(skills=[skill_a, skill_b, skill_c])

client = OpenAIChatCompletionClient(
    endpoint=os.environ["AZURE_AI_PROJECT_ENDPOINT"],
    credential=DefaultAzureCredential(),
    deployment="gpt-4o",
)

agent = client.as_agent(
    name="my-agent",
    instructions="System prompt telling the agent its role and available skills.",
    context_providers=[skills_provider],
)

# Run the agent
response = await agent.run("User message here")
print(response.text)
```

---

## Testing Patterns

### 1. Test executors directly via `._original_func`

The `@executor` decorator wraps the function. Access the raw async function for unit tests:

```python
from my_package.executors import my_node
from unittest.mock import AsyncMock

async def test_my_node():
    msg = InputMsg(text="hello")
    ctx = AsyncMock()
    await my_node._original_func(msg, ctx)
    ctx.send_message.assert_called_once()
    result = ctx.send_message.call_args[0][0]
    assert result.result == {"processed": "hello"}
```

### 2. Mock at the LLM boundary

Create a single utility function (e.g., `get_openai_client_from_project()`) that all executors import. Mock that one function in tests:

```python
with patch("my_package.executors.get_openai_client_from_project", return_value=mock_client):
    await generate_json._original_func(msg, ctx)
```

### 3. Mock agents

When an executor uses an Agent (not a raw client), mock the agent object:

```python
with patch("my_package.eval_reader_agent.agent") as mock_agent:
    mock_agent.run = AsyncMock(return_value=MagicMock(text='{"key": "value"}'))
    await eval_reasoning._original_func(batch_result, ctx)
```

### 4. Integration tests with real data, mocked I/O

- Use real fixture files (PDFs, JSONs) for data flow.
- Mock only the expensive boundary (LLM calls, OCR if slow).
- Use `tmp_path` + `shutil.copytree` for tests that mutate files.
- For git-dependent tests, init a temp repo in the fixture.

### 5. Marker strategy

```ini
[tool.pytest.ini_options]
markers = [
    "ocr: requires Tesseract binary",
    "live: makes real Azure LLM calls",
    "integration: cross-system tests",
    "git_integration: invokes git subprocess",
]
```

Run fast tests: `pytest -m "not ocr and not live"`

### 6. Condition routing tests

Test edge conditions as pure functions — they're just `(message) -> bool`:

```python
def test_condition_fires_when_var_set(monkeypatch):
    monkeypatch.setenv("MY_VAR", "value")
    cond = _resolve_condition({"type": "env_check", "variable": "MY_VAR", "expect": "set"})
    assert cond(some_message) is True
```

---

## Local Dev vs Cloud Differences

| Aspect | Local | Cloud (Azure AI Foundry) |
|--------|-------|--------------------------|
| **Auth** | `az login` → `DefaultAzureCredential()` picks up CLI token | Managed Identity → same `DefaultAzureCredential()` code works |
| **OpenAI client** | `AIProjectClient(endpoint=..., credential=...).get_openai_client()` | Same — the endpoint is the Foundry project URL |
| **Env vars** | `.env` file loaded with `python-dotenv` | Set in App Service / Container Apps config |
| **Checkpoint storage** | `InMemoryCheckpointStorage()` — fine for dev | Same unless you need durable checkpoints (then use CosmosDB storage) |
| **Model deployment** | Use whatever deployment name is in your Foundry project | Same — just ensure the deployment exists in the target project |
| **Evaluation** | `run_local()` — in-process, stdlib only | Can also use `run_evaluation_sdk.py` for Foundry-hosted eval runs |
| **Fallback routing** | `env_check` on `AZURE_OPENAI_ENDPOINT` routes to dummy executor | In cloud, the var is always set — dummy path never fires |

### Key gotchas

1. **`get_openai_client_from_project()` returns a sync client** (not async) when using `AIProjectClient.get_openai_client()`. Use `client.chat.completions.create(...)` (sync), not `await`.

2. **Executor streaming**: `workflow.run(msg, stream=True)` yields events. If you just want the final output, iterate until `event.type == "output"`.

3. **Model name vs deployment name**: The `model` param in `client.chat.completions.create(model=...)` is the **deployment name** in Azure, not the model name (e.g., `"gpt-4o"` is a deployment, the underlying model might be different).

4. **Skills return strings**: Script functions must return `str`. If you need structured data, `json.dumps()` it and document the format in the skill content.

5. **`@executor` wraps your function**: The original is at `fn._original_func`. Tests must call that, not the decorated version (which expects the framework runtime).

6. **YAML → import resolution**: Executor file paths in `workflow.yaml` are relative to the package directory. Use dotted module paths internally: `"executors.py"` → imports `.executors`, `"executors/validate.py"` → imports `.executors.validate`.

---

## Project Layout (Recommended)

```
src/
  my_package/
    __init__.py
    workflow.yaml           # declarative graph
    assemble.py             # YAML → WorkflowBuilder
    workflow.py             # build + run helpers
    executors.py            # executor functions + message dataclasses
    utils.py                # shared (e.g., get_openai_client)
    skills/
      __init__.py           # exports ALL_SKILLS list
      planner.py            # read-only skill
      writer.py             # write skill (creates files)
      editor.py             # write skill (edits YAML)
      validator.py          # validation skill
      agent.py              # wires skills into an Agent
    evaluation/
      __init__.py           # exports evaluate()
      harness.py            # unified entry point
      flatten.py            # JSON → flat dict
      scorers.py            # pure scoring functions
      runners/
        local.py            # in-process scorer
        foundry.py          # Azure AI Foundry SDK runner
tests/
  conftest.py               # fixtures: data paths, mock clients
  test_workflow.py           # condition routing, graph construction
  test_integration.py       # L1/L2/L3 integration (mocked LLM)
  test_integration_live.py  # full graph traversal with git sandbox
```

---

## Deployment Checklist

1. **Env vars**: `AZURE_AI_PROJECT_ENDPOINT`, `AZURE_OPENAI_DEPLOYMENT_NAME`, any service-specific vars.
2. **Auth**: Ensure the deployed identity has `Cognitive Services OpenAI User` role on the Foundry project.
3. **Dependencies**: `agent-framework==1.2.1` must be pinned — the API surface changes between versions.
4. **Fallback paths**: Remove or gate dummy executors in production (they exist for local dev without credentials).
5. **Checkpoint storage**: For durable workflows, swap `InMemoryCheckpointStorage` for a persistent backend.
6. **Streaming vs batch**: `workflow.run(msg, stream=True)` for real-time; collect events for batch processing.
