"""Workflow Validator skill.

Validates the workflow can assemble and optionally runs the evaluation harness.
"""

from pathlib import Path

from agent_framework import Skill

workflow_validator = Skill(
    name="workflow-validator",
    description=(
        "Validate workflow assembly and run the evaluation harness. "
        "Use after making changes to verify the workflow still works."
    ),
    content="""\
Use this skill after making changes to verify correctness.

## Scripts

- `validate` — Check that workflow.yaml assembles into a valid Workflow object
- `run_eval` — Execute the evaluation harness against the current workflow
- `dry_run` — Run the workflow on a single input file without evaluation

## Validation Checks

The `validate` script performs:
1. YAML parsing — Is the file valid YAML?
2. Import resolution — Can all executor functions be imported?
3. Edge validity — Do all edges reference existing nodes?
4. Start node — Does the start node exist?
5. Assembly — Does `load_workflow()` succeed?

## Running Evaluation

The `run_eval` script:
1. Builds the workflow from current yaml
2. Processes all PDFs in the eval dataset
3. Compares output against ground truth
4. Returns structured metrics (accuracy, precision, recall)
""",
)

_WORKFLOW_DIR = Path(__file__).parent.parent


@workflow_validator.script(name="validate", description="Validate that workflow.yaml assembles into a runnable Workflow")
def validate() -> str:
    """Check if the workflow can be assembled without errors."""
    import traceback

    import yaml

    yaml_path = _WORKFLOW_DIR / "workflow.yaml"

    # Step 1: Parse YAML
    try:
        with open(yaml_path) as f:
            spec = yaml.safe_load(f)
    except Exception as e:
        return f"FAIL: YAML parse error: {e}"

    errors = []

    # Step 2: Check required fields
    for field in ("name", "start", "nodes", "edges"):
        if field not in spec:
            errors.append(f"Missing required field: {field}")

    if errors:
        return "FAIL:\n" + "\n".join(f"  - {e}" for e in errors)

    # Step 3: Validate edges reference existing nodes
    node_ids = set(spec["nodes"].keys())
    for i, edge in enumerate(spec.get("edges", [])):
        if edge["from"] not in node_ids:
            errors.append(f"Edge {i}: source '{edge['from']}' not in nodes")
        if edge["to"] not in node_ids:
            errors.append(f"Edge {i}: target '{edge['to']}' not in nodes")

    # Step 4: Check start node
    if spec.get("start") not in node_ids:
        errors.append(f"Start node '{spec.get('start')}' not in nodes")

    # Step 5: Check executor files exist
    for node_id, node in spec["nodes"].items():
        file_path = _WORKFLOW_DIR / node["file"]
        if not file_path.exists():
            errors.append(f"Node '{node_id}': file not found: {node['file']}")

    if errors:
        return "FAIL:\n" + "\n".join(f"  - {e}" for e in errors)

    # Step 6: Full assembly
    try:
        from src.graph_workflows.repair_orders.assemble import load_workflow

        wf = load_workflow(str(yaml_path))
        return f"PASS: Workflow '{spec['name']}' assembled successfully ({len(spec['nodes'])} nodes, {len(spec['edges'])} edges)"
    except Exception as e:
        tb = traceback.format_exc()
        return f"FAIL: Assembly error:\n{tb}"


@workflow_validator.script(name="run_eval", description="Run the evaluation harness on the current workflow and return metrics")
def run_eval(metrics: str = "accuracy,precision,recall") -> str:
    """Run the evaluation harness and return results.

    Args:
        metrics: Comma-separated list of metrics to compute (default: accuracy,precision,recall)
    """
    import asyncio
    import json
    import traceback

    try:
        from src.graph_workflows.repair_orders.evaluation import evaluate

        eval_dataset = _WORKFLOW_DIR / "evaluation" / "eval_dataset.jsonl"
        metrics_list = [m.strip() for m in metrics.split(",")]

        result = evaluate(
            dataset_path=str(eval_dataset),
            metrics=metrics_list,
        )
        return json.dumps(result, indent=2)
    except Exception as e:
        tb = traceback.format_exc()
        return f"FAIL: Evaluation error:\n{tb}"


@workflow_validator.script(name="dry_run", description="Run the workflow on a single PDF file and return the output")
def dry_run(pdf_path: str) -> str:
    """Run the workflow on a single input and return the result.

    Args:
        pdf_path: Path to a PDF file to process
    """
    import asyncio
    import json
    import traceback

    try:
        from src.graph_workflows.repair_orders.assemble import load_workflow
        from src.graph_workflows.repair_orders.executors import RepairOrderPDF

        workflow = load_workflow()
        input_msg = RepairOrderPDF(path=pdf_path)

        result = asyncio.run(workflow.run(input_msg))

        if hasattr(result, "__dataclass_fields__"):
            import dataclasses
            return json.dumps(dataclasses.asdict(result), indent=2, default=str)
        return str(result)
    except Exception as e:
        tb = traceback.format_exc()
        return f"FAIL: Dry run error:\n{tb}"
