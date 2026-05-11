from __future__ import annotations

import json
from pathlib import Path

import typer
import yaml

from clo.adapters.cli_process import CLIProcessAdapter
from clo.cli.app import OutputFormat, OutputOption, PluginDirOption, app, get_plugin_dir, output_error, output_result
from clo.models.evaluation import ExecutionConfig
from clo.models.manifest import Manifest
from clo.models.policy import Policy


@app.command()
def evaluate(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Run the evaluator against current plugin state (no git ops)."""
    base = Path(get_plugin_dir(plugin_dir))

    manifest_path = base / "clo" / "manifest.json"
    if not manifest_path.exists():
        output_error("MANIFEST_NOT_FOUND", f"Manifest not found: {manifest_path}", output)
        return

    manifest = Manifest.model_validate_json(manifest_path.read_text())

    policy_path = base / "clo" / "policy.yaml"
    policy = Policy.model_validate(yaml.safe_load(policy_path.read_text())) if policy_path.exists() else Policy(objective={"primary_metric": "accuracy"})

    adapter = CLIProcessAdapter()
    config = ExecutionConfig(
        policy_path=policy_path,
        trace_dir=base / "clo" / "traces",
    )
    result = adapter.run_and_evaluate(base, manifest, config)
    output_result(result, output)
