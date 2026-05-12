"""Executor Writer skill.

Creates or modifies executor files for the workflow.
"""

from pathlib import Path

from agent_framework import Skill

executor_writer = Skill(
    name="executor-writer",
    description=(
        "Create or modify executor files. "
        "Use when the change plan requires a new executor or modifying an existing one."
    ),
    content="""\
Use this skill to create or update executors.

## Executor Pattern

Every executor MUST follow this pattern:

```python
\"\"\"<description>.\"\"\"

import json
from agent_framework import WorkflowContext, executor
# Import message types from the executors module
from .executors import InputType, OutputType


@executor(id="<node_id>")
async def <function_name>(msg: InputType, ctx: WorkflowContext[OutputType]) -> None:
    \"\"\"<docstring>.\"\"\"
    # ... implementation ...
    await ctx.send_message(result)  # for intermediate nodes
    # OR
    await ctx.yield_output(result)  # for terminal nodes (final output)
```

## Rules

- The `@executor(id=...)` MUST match the node ID in workflow.yaml
- Use `ctx.send_message(result)` to forward to the next node
- Use `ctx.yield_output(result)` for terminal nodes that produce final output
- One function per file when using `executors/` subdirectory
- Multiple functions OK in a single `executors.py` file
- Import message types from the executors module

## Scripts

- `write_executor` — Write an executor file to disk
- `read_executor` — Read an existing executor file
- `list_types` — Show available message dataclasses
""",
)

_WORKFLOW_DIR = Path(__file__).parent.parent


@executor_writer.script(name="write_executor", description="Create or overwrite an executor file")
def write_executor(file_path: str, source_code: str) -> str:
    """Write an executor file to disk.

    Args:
        file_path: Relative path from the repair_orders directory (e.g. "executors/validate.py")
        source_code: The complete Python source code for the executor
    """
    target = _WORKFLOW_DIR / file_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source_code)
    return f"Written: {file_path} ({len(source_code)} bytes)"


@executor_writer.script(name="read_executor", description="Read an existing executor file")
def read_executor(file_path: str) -> str:
    """Read the contents of an executor file.

    Args:
        file_path: Relative path from the repair_orders directory
    """
    target = _WORKFLOW_DIR / file_path
    if not target.exists():
        return f"Error: file not found: {file_path}"
    return target.read_text()


@executor_writer.script(name="list_types", description="List available message dataclasses that can be used as input/output types")
def list_types() -> str:
    """Return the message type definitions available for executors."""
    import importlib
    import inspect

    mod = importlib.import_module("src.graph_workflows.repair_orders.executors")
    types_info = []
    for name, obj in inspect.getmembers(mod):
        if inspect.isclass(obj) and hasattr(obj, "__dataclass_fields__"):
            fields = ", ".join(f"{k}: {v.type}" for k, v in obj.__dataclass_fields__.items())
            types_info.append(f"{name}({fields})")
    return "\n".join(types_info)
