"""Foundry evaluation runner.

Publishes evaluators and submits eval dataset to Azure AI Foundry.
Requires Azure credentials and AZURE_AI_PROJECT_ENDPOINT.
"""

import inspect
import os
import time

from ..scorers import SCORERS

# Foundry evaluator name prefix
_EVALUATOR_PREFIX = "repair_order_"


def _get_grade_source(metric_name: str) -> str:
    """Generate the grade() source string for Foundry from the scorer function.

    Wraps the scorer in the Foundry contract: grade(*, predicted, ground_truth) -> dict
    """
    # The Foundry grade function receives predicted/ground_truth as keyword args
    # and must return {'result': float}
    return (
        f"def grade(*, predicted: str, ground_truth: str) -> dict:\n"
        f"    import json\n"
        f"    try:\n"
        f"        pf = json.loads(predicted)\n"
        f"        gf = json.loads(ground_truth)\n"
        f"        {'all_keys = set(pf) | set(gf)' if metric_name == 'accuracy' else ''}\n"
        + _metric_body(metric_name)
        + f"    except Exception:\n"
        f"        return {{'result': 0.0}}\n"
    )


def _metric_body(metric_name: str) -> str:
    if metric_name == "accuracy":
        return (
            "        if not all_keys:\n"
            "            return {'result': 0.0}\n"
            "        correct = sum(\n"
            "            1 for k in all_keys\n"
            "            if pf.get(k) is not None and gf.get(k) is not None\n"
            "            and pf[k].lower() == gf[k].lower()\n"
            "        )\n"
            "        return {'result': correct / len(all_keys)}\n"
        )
    elif metric_name == "precision":
        return (
            "        if not pf:\n"
            "            return {'result': 0.0}\n"
            "        correct = sum(\n"
            "            1 for k, v in pf.items()\n"
            "            if gf.get(k) is not None and v.lower() == gf[k].lower()\n"
            "        )\n"
            "        return {'result': correct / len(pf)}\n"
        )
    elif metric_name == "recall":
        return (
            "        if not gf:\n"
            "            return {'result': 0.0}\n"
            "        correct = sum(\n"
            "            1 for k, v in gf.items()\n"
            "            if pf.get(k) is not None and pf[k].lower() == v.lower()\n"
            "        )\n"
            "        return {'result': correct / len(gf)}\n"
        )
    return "        return {'result': 0.0}\n"


def publish_evaluators(project_client) -> dict[str, str]:
    """Publish all scorers as Foundry evaluators.

    Returns dict mapping metric name to evaluator version.
    """
    from azure.ai.projects.models import EvaluatorCategory, EvaluatorDefinitionType

    _DATA_SCHEMA = {
        "type": "object",
        "required": ["predicted", "ground_truth"],
        "properties": {
            "predicted": {"type": "string"},
            "ground_truth": {"type": "string"},
        },
    }

    _METRIC = {
        "result": {
            "type": "continuous",
            "desirable_direction": "increase",
            "min_value": 0.0,
            "max_value": 1.0,
        }
    }

    versions = {}
    for metric_name in SCORERS:
        evaluator_name = f"{_EVALUATOR_PREFIX}{metric_name}"
        code_text = _get_grade_source(metric_name)

        ev = project_client.beta.evaluators.create_version(
            name=evaluator_name,
            evaluator_version={
                "name": evaluator_name,
                "categories": [EvaluatorCategory.QUALITY],
                "display_name": f"Repair Order {metric_name.title()}",
                "description": f"Field-level {metric_name} for repair order extraction.",
                "definition": {
                    "type": EvaluatorDefinitionType.CODE,
                    "code_text": code_text,
                    "metrics": _METRIC,
                    "data_schema": _DATA_SCHEMA,
                },
            },
        )
        versions[metric_name] = ev.version

    return versions


def run_foundry(
    rows: list[dict],
    metrics: list[str] | None = None,
    run_name: str = "repair-order-eval",
) -> dict:
    """Submit eval rows to Foundry and poll for results.

    Args:
        rows: List of dicts with 'predicted' and 'ground_truth' (JSON strings).
        metrics: Which metrics to run. Defaults to all.
        run_name: Name for the eval run on Foundry.

    Returns:
        Dict mapping metric name to result with score and Foundry metadata.
    """
    from azure.ai.projects import AIProjectClient
    from azure.identity import DefaultAzureCredential
    from dotenv import load_dotenv
    from openai.types.eval_create_params import DataSourceConfigCustom
    from openai.types.evals.create_eval_jsonl_run_data_source_param import (
        CreateEvalJSONLRunDataSourceParam,
        SourceFileContent,
        SourceFileContentContent,
    )

    load_dotenv()

    if metrics is None:
        metrics = list(SCORERS.keys())

    endpoint = os.environ["AZURE_AI_PROJECT_ENDPOINT"]
    project_client = AIProjectClient(
        endpoint=endpoint,
        credential=DefaultAzureCredential(),
    )
    openai_client = project_client.get_openai_client()

    evaluator_names = [f"{_EVALUATOR_PREFIX}{m}" for m in metrics]

    data_source_config = DataSourceConfigCustom(
        type="custom",
        item_schema={
            "type": "object",
            "properties": {
                "predicted": {"type": "string"},
                "ground_truth": {"type": "string"},
            },
            "required": ["predicted", "ground_truth"],
        },
        include_sample_schema=True,
    )

    testing_criteria = [
        {
            "type": "azure_ai_evaluator",
            "name": name,
            "evaluator_name": name,
            "data_mapping": {
                "predicted": "{{item.predicted}}",
                "ground_truth": "{{item.ground_truth}}",
            },
        }
        for name in evaluator_names
    ]

    eval_object = openai_client.evals.create(
        name=run_name,
        data_source_config=data_source_config,
        testing_criteria=testing_criteria,
    )

    eval_run = openai_client.evals.runs.create(
        eval_id=eval_object.id,
        name=f"{run_name}-run",
        data_source=CreateEvalJSONLRunDataSourceParam(
            type="jsonl",
            source=SourceFileContent(
                type="file_content",
                content=[
                    SourceFileContentContent(item=row) for row in rows
                ],
            ),
        ),
    )

    # Poll until complete
    while True:
        run = openai_client.evals.runs.retrieve(run_id=eval_run.id, eval_id=eval_object.id)
        if run.status in ("completed", "failed"):
            break
        time.sleep(5)

    # Extract results
    results = {}
    report_url = getattr(run, "report_url", None)

    output_items = list(
        openai_client.evals.runs.output_items.list(run_id=run.id, eval_id=eval_object.id)
    )

    for metric_name in metrics:
        results[metric_name] = {
            "score": None,
            "mode": "foundry",
        }

    # Parse scores from output items if available
    if hasattr(run, "result_counts") and run.result_counts:
        for metric_name in metrics:
            eval_name = f"{_EVALUATOR_PREFIX}{metric_name}"
            if hasattr(run, "results") and eval_name in getattr(run, "results", {}):
                results[metric_name]["score"] = run.results[eval_name]

    results["_foundry"] = {
        "eval_id": eval_object.id,
        "run_id": eval_run.id,
        "status": run.status,
        "report_url": report_url,
        "output_items": [str(oi) for oi in output_items],
    }

    return results
