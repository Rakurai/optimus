from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import (
    OutputFormat,
    OutputOption,
    PluginDirOption,
    app,
    get_plugin_dir,
    output_result,
)
from clo.cli.plugin_templates import write_plugin_scripts


@app.command()
def init(
    runtime: Annotated[str, typer.Option("--runtime", "-r", help="Runtime label recorded in the manifest")] = "cli",
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Initialize clo/ directory for an existing plugin.

    Writes a manifest with an empty surface, a policy, a runner and an evaluator.

    Keeps any file that already exists.

    Declare the surface and replace the evaluator's placeholder score before you optimize.
    """
    base = Path(get_plugin_dir(plugin_dir))
    clo_dir = base / "clo"
    clo_dir.mkdir(exist_ok=True)

    manifest = {
        "id": base.name,
        "name": base.name,
        "runtime": {"type": runtime, "entrypoint": "python plugin/run.py"},
        "surface": [],
        "secrets": {"required": [], "optional": []},
    }

    manifest_path = clo_dir / "manifest.json"
    if not os.path.lexists(manifest_path):
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")

    policy_path = clo_dir / "policy.yaml"
    if not os.path.lexists(policy_path):
        policy_path.write_text(
            "objective:\n  primary_metric: accuracy\n  direction: maximize\n\n"
            "stop_conditions:\n  max_iterations: 20\n"
        )

    write_plugin_scripts(clo_dir)

    if output == OutputFormat.json:
        output_result({"initialized": True, "path": str(clo_dir)}, output)
    else:
        typer.echo(f"Initialized clo/ at {clo_dir}")
