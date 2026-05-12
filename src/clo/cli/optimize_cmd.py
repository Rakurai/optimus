from __future__ import annotations

from pathlib import Path

import typer
import yaml

from clo.adapters.cli_process import CLIProcessAdapter
from clo.cli.app import (
    OutputFormat,
    OutputOption,
    PluginDirOption,
    app,
    get_plugin_dir,
    output_error,
    output_result,
)
from clo.core.run_loop import RunConfig, optimize
from clo.models.manifest import Manifest
from clo.models.policy import Policy


@app.command(name="optimize")
def optimize_cmd(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
    run_id: str = typer.Option("", help="Override run ID"),
) -> None:
    """Run the optimization loop."""
    base = Path(get_plugin_dir(plugin_dir))

    manifest_path = base / "clo" / "manifest.json"
    if not manifest_path.exists():
        output_error("MANIFEST_NOT_FOUND", f"Manifest not found: {manifest_path}", output)
        return

    manifest = Manifest.model_validate_json(manifest_path.read_text())

    policy_path = base / "clo" / "policy.yaml"
    if not policy_path.exists():
        output_error("POLICY_NOT_FOUND", f"Policy not found: {policy_path}", output)
        return

    policy = Policy.model_validate(yaml.safe_load(policy_path.read_text()))

    config = RunConfig(
        manifest=manifest,
        policy=policy,
        repo_path=base,
        adapter=CLIProcessAdapter(),
        run_id=run_id or None,
        json_output=(output == OutputFormat.json),
    )

    result = optimize(config)
    output_result(result, output)
