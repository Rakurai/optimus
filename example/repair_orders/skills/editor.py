"""Manifest Editor skill.

Updates workflow.yaml to add/remove nodes and edges.
"""

from pathlib import Path

import yaml
from agent_framework import Skill

manifest_editor = Skill(
    name="manifest-editor",
    description=(
        "Update workflow.yaml to add/remove nodes and edges. "
        "Use after executor files are created to wire them into the workflow graph."
    ),
    content="""\
Use this skill to modify the workflow manifest (workflow.yaml).

## YAML Structure

```yaml
name: workflow_name
description: what it does
start: first_node_id

nodes:
  node_id:
    file: executors.py          # or executors/my_node.py
    function: function_name
    input: InputMessageType
    output: OutputMessageType
    description: what this node does

edges:
  - from: source_node_id
    to: target_node_id
    condition:                  # optional
      type: env_check           # or "custom" or omit for unconditional
      variable: ENV_VAR_NAME
      expect: set               # or "unset"
```

## Scripts

- `add_node` — Add a node entry to workflow.yaml
- `remove_node` — Remove a node and all its edges
- `add_edge` — Connect two nodes with an optional condition
- `remove_edge` — Disconnect two nodes
- `set_start` — Change the start node

## Rules

- Node IDs must be unique
- Edge source/target must reference existing node IDs
- The start node must exist in nodes
- Removing a node automatically removes all edges referencing it
""",
)

_YAML_PATH = Path(__file__).parent.parent / "workflow.yaml"


def _load_spec() -> dict:
    with open(_YAML_PATH) as f:
        return yaml.safe_load(f)


def _save_spec(spec: dict) -> None:
    with open(_YAML_PATH, "w") as f:
        yaml.dump(spec, f, default_flow_style=False, sort_keys=False)


@manifest_editor.script(name="add_node", description="Add a node to workflow.yaml")
def add_node(
    node_id: str,
    file: str,
    function: str,
    input_type: str,
    output_type: str,
    description: str,
) -> str:
    """Add a node entry to workflow.yaml.

    Args:
        node_id: Unique identifier for the node (must match @executor id)
        file: Path to the executor file relative to repair_orders/
        function: Function name within the file
        input_type: Input message dataclass name
        output_type: Output message dataclass name
        description: What this node does
    """
    spec = _load_spec()

    if node_id in spec["nodes"]:
        return f"Error: node '{node_id}' already exists"

    spec["nodes"][node_id] = {
        "file": file,
        "function": function,
        "input": input_type,
        "output": output_type,
        "description": description,
    }
    _save_spec(spec)
    return f"Added node: {node_id}"


@manifest_editor.script(name="remove_node", description="Remove a node and all its edges from workflow.yaml")
def remove_node(node_id: str) -> str:
    """Remove a node and all edges referencing it.

    Args:
        node_id: The node to remove
    """
    spec = _load_spec()

    if node_id not in spec["nodes"]:
        return f"Error: node '{node_id}' not found. Available: {list(spec['nodes'].keys())}"

    if spec.get("start") == node_id:
        return f"Error: cannot remove start node '{node_id}'. Change start node first."

    del spec["nodes"][node_id]
    removed_edges = [e for e in spec["edges"] if e["from"] == node_id or e["to"] == node_id]
    spec["edges"] = [e for e in spec["edges"] if e["from"] != node_id and e["to"] != node_id]
    _save_spec(spec)
    return f"Removed node: {node_id} (and {len(removed_edges)} edge(s))"


@manifest_editor.script(name="add_edge", description="Add an edge between two nodes")
def add_edge(
    from_node: str,
    to_node: str,
    condition_type: str = None,
    condition_variable: str = None,
    condition_expect: str = None,
    condition_function: str = None,
) -> str:
    """Add an edge to workflow.yaml.

    Args:
        from_node: Source node ID
        to_node: Target node ID
        condition_type: "env_check", "custom", or None for unconditional
        condition_variable: Env var name (for env_check)
        condition_expect: "set" or "unset" (for env_check)
        condition_function: Dotted path to function (for custom)
    """
    spec = _load_spec()

    if from_node not in spec["nodes"]:
        return f"Error: source node '{from_node}' not found"
    if to_node not in spec["nodes"]:
        return f"Error: target node '{to_node}' not found"

    edge: dict = {"from": from_node, "to": to_node}

    if condition_type == "env_check":
        if not condition_variable or not condition_expect:
            return "Error: env_check requires condition_variable and condition_expect"
        edge["condition"] = {
            "type": "env_check",
            "variable": condition_variable,
            "expect": condition_expect,
        }
    elif condition_type == "custom":
        if not condition_function:
            return "Error: custom condition requires condition_function"
        edge["condition"] = {
            "type": "custom",
            "function": condition_function,
        }

    spec["edges"].append(edge)
    _save_spec(spec)

    cond_str = f" (condition: {condition_type})" if condition_type else ""
    return f"Added edge: {from_node} -> {to_node}{cond_str}"


@manifest_editor.script(name="remove_edge", description="Remove an edge between two nodes")
def remove_edge(from_node: str, to_node: str) -> str:
    """Remove all edges from source to target.

    Args:
        from_node: Source node ID
        to_node: Target node ID
    """
    spec = _load_spec()
    original_count = len(spec["edges"])
    spec["edges"] = [
        e for e in spec["edges"]
        if not (e["from"] == from_node and e["to"] == to_node)
    ]
    removed = original_count - len(spec["edges"])
    _save_spec(spec)
    return f"Removed {removed} edge(s): {from_node} -> {to_node}"


@manifest_editor.script(name="set_start", description="Change the workflow start node")
def set_start(node_id: str) -> str:
    """Set the start node of the workflow.

    Args:
        node_id: The node to use as the entry point
    """
    spec = _load_spec()
    if node_id not in spec["nodes"]:
        return f"Error: node '{node_id}' not found"
    spec["start"] = node_id
    _save_spec(spec)
    return f"Start node set to: {node_id}"
