"""Workflow Planner skill.

Read-only skill that inspects the current workflow topology.
The agent uses this to understand what exists before planning changes.
"""

from pathlib import Path

from agent_framework import Skill

workflow_planner = Skill(
    name="workflow-planner",
    description=(
        "Read workflow.yaml to understand the current workflow topology. "
        "Use when you need to see what nodes and edges exist before making changes."
    ),
    content="""\
Use this skill to inspect the current workflow before planning modifications.

## Scripts

- `read_manifest` — Returns the full workflow.yaml contents (nodes, edges, start node)
- `get_node_details` — Returns the source code of a specific node's executor

## Workflow

1. Call `read_manifest` to see the full topology
2. Identify which nodes and edges need to change
3. Call `get_node_details` for any node you need to understand deeply
4. Produce a change plan describing what to add/remove/modify

## Change Plan Format

After reading the workflow, produce a plan like:

```yaml
summary: "description of change"
nodes_to_add:
  - id: node_name
    file: executors.py  (or executors/new_file.py)
    function: function_name
    input: InputType
    output: OutputType
    description: what it does
nodes_to_remove: [node_id, ...]
edges_to_add:
  - from: source_node
    to: target_node
    condition: {type: env_check, variable: VAR, expect: set}  # optional
edges_to_remove:
  - from: source_node
    to: target_node
```
""",
)

_WORKFLOW_DIR = Path(__file__).parent.parent


@workflow_planner.script(name="read_manifest", description="Read the current workflow.yaml and return its contents")
def read_manifest() -> str:
    """Return the full workflow.yaml contents."""
    yaml_path = _WORKFLOW_DIR / "workflow.yaml"
    if not yaml_path.exists():
        return "Error: workflow.yaml not found"
    return yaml_path.read_text()


@workflow_planner.script(name="get_node_details", description="Read the executor source code for a specific node by its ID")
def get_node_details(node_id: str) -> str:
    """Return the source code of a node's executor file."""
    import yaml

    yaml_path = _WORKFLOW_DIR / "workflow.yaml"
    with open(yaml_path) as f:
        spec = yaml.safe_load(f)

    if node_id not in spec["nodes"]:
        available = list(spec["nodes"].keys())
        return f"Error: node '{node_id}' not found. Available: {available}"

    node = spec["nodes"][node_id]
    file_path = _WORKFLOW_DIR / node["file"]

    if not file_path.exists():
        return f"Error: file not found: {node['file']}"

    source = file_path.read_text()

    # If it's a multi-executor file, try to extract just the relevant function
    func_name = node.get("function", node_id)
    lines = source.split("\n")
    start_idx = None
    end_idx = None

    for i, line in enumerate(lines):
        if f"def {func_name}" in line or f"async def {func_name}" in line:
            # Find the decorator above
            start_idx = i
            for j in range(i - 1, -1, -1):
                if lines[j].strip().startswith("@"):
                    start_idx = j
                elif lines[j].strip() == "" or lines[j].strip().startswith("#"):
                    continue
                else:
                    break
            break

    if start_idx is not None:
        # Find end of function
        for i in range(start_idx + 1, len(lines)):
            if lines[i] and not lines[i][0].isspace() and not lines[i].startswith("#"):
                end_idx = i
                break
        end_idx = end_idx or len(lines)
        return "\n".join(lines[start_idx:end_idx])

    return source


@workflow_planner.script(name="list_message_types", description="List available message dataclasses that flow between nodes")
def list_message_types() -> str:
    """Return the message type definitions from executors.py."""
    import inspect
    import importlib

    mod = importlib.import_module("src.graph_workflows.repair_orders.executors")
    types_info = []
    for name, obj in inspect.getmembers(mod):
        if inspect.isclass(obj) and hasattr(obj, "__dataclass_fields__"):
            fields = []
            for k, v in obj.__dataclass_fields__.items():
                fields.append(f"    {k}: {v.type}")
            types_info.append(f"@dataclass\nclass {name}:\n" + "\n".join(fields))

    return "\n\n".join(types_info)
