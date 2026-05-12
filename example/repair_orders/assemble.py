"""Assemble a workflow graph from workflow.yaml.

Reads the declarative YAML manifest, imports executor functions from
their referenced files, resolves edge conditions, and builds a
WorkflowBuilder graph ready to run.

Usage:
    from .assemble import load_workflow

    workflow = load_workflow()  # uses workflow.yaml in this directory
    async for event in workflow.run(input_msg, stream=True):
        ...
"""

import importlib
import os
from pathlib import Path
from typing import Any, Callable

import yaml
from agent_framework import InMemoryCheckpointStorage, WorkflowBuilder


_DEFAULT_YAML = Path(__file__).parent / "workflow.yaml"


def load_workflow(yaml_path: str | Path | None = None):
    """Read workflow.yaml and build the runtime graph.

    Args:
        yaml_path: Path to the YAML manifest. Defaults to workflow.yaml
                   in the same directory as this file.

    Returns:
        A built Workflow instance ready for .run().
    """
    if yaml_path is None:
        yaml_path = _DEFAULT_YAML

    with open(yaml_path) as f:
        spec = yaml.safe_load(f)

    # Import executor functions from their referenced files
    executors = _import_executors(spec["nodes"])

    # Build the workflow graph
    start_id = spec["start"]
    builder = WorkflowBuilder(
        start_executor=executors[start_id],
        checkpoint_storage=InMemoryCheckpointStorage(),
    )

    # Wire edges
    for edge in spec["edges"]:
        source = executors[edge["from"]]
        target = executors[edge["to"]]
        condition = _resolve_condition(edge.get("condition"))

        if condition is not None:
            builder.add_edge(source, target, condition=condition)
        else:
            builder.add_edge(source, target)

    return builder.build()


def _import_executors(nodes: dict) -> dict[str, Any]:
    """Import executor functions from their referenced module files.

    Each node spec has:
        file: relative module path (e.g. "executors.py" or "executors/extract_images.py")
        function: the function name within that module

    Returns a dict mapping node_id -> executor function.
    """
    executors = {}
    for node_id, node_spec in nodes.items():
        file_path = node_spec["file"]
        func_name = node_spec["function"]

        # Convert file path to module path relative to this package
        # "executors.py" -> "executors"
        # "executors/extract_images.py" -> "executors.extract_images"
        module_name = file_path.removesuffix(".py").replace("/", ".")

        mod = importlib.import_module(f".{module_name}", package=__package__)
        executors[node_id] = getattr(mod, func_name)

    return executors


def _resolve_condition(condition_spec: dict | None) -> Callable | None:
    """Turn a YAML condition spec into a callable for edge routing.

    Supported condition types:
        - env_check: check if an environment variable is set/unset
        - custom: import a function from a module
        - always: unconditional (returns None, same as no condition)
    """
    if condition_spec is None:
        return None

    cond_type = condition_spec["type"]

    if cond_type == "env_check":
        var = condition_spec["variable"]
        expect_set = condition_spec["expect"] == "set"

        def check_env(message: Any) -> bool:
            return bool(os.getenv(var)) == expect_set

        return check_env

    if cond_type == "custom":
        func_ref = condition_spec["function"]
        module_path, func_name = func_ref.rsplit(".", 1)
        mod = importlib.import_module(f".{module_path}", package=__package__)
        return getattr(mod, func_name)

    if cond_type == "always":
        return None

    raise ValueError(f"Unknown condition type: {cond_type}")


def get_workflow_spec(yaml_path: str | Path | None = None) -> dict:
    """Read and return the raw workflow spec (for inspection/validation).

    Useful for an LLM to read the current workflow structure without
    importing any executor code.
    """
    if yaml_path is None:
        yaml_path = _DEFAULT_YAML

    with open(yaml_path) as f:
        return yaml.safe_load(f)
