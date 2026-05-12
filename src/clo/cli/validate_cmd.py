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
from clo.models.manifest import Manifest
from clo.models.policy import Policy


@app.command()
def validate(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Check manifest, surface, evaluator, policy, secrets."""
    base = Path(get_plugin_dir(plugin_dir))
    errors: list[str] = []

    manifest_path = base / "clo" / "manifest.json"
    if not manifest_path.exists():
        output_error("MANIFEST_NOT_FOUND", f"Manifest not found: {manifest_path}", output)
        return

    try:
        manifest = Manifest.model_validate_json(manifest_path.read_text())
    except Exception as e:
        output_error("MANIFEST_INVALID", f"Invalid manifest: {e}", output)
        return

    policy_path = base / "clo" / "policy.yaml"
    if not policy_path.exists():
        errors.append("Policy file not found: clo/policy.yaml")
    else:
        try:
            Policy.model_validate(yaml.safe_load(policy_path.read_text()))
        except Exception as e:
            errors.append(f"Invalid policy: {e}")

    adapter = CLIProcessAdapter()
    adapter_errors = adapter.validate(base, manifest)
    errors.extend(e.message for e in adapter_errors)

    for entry in manifest.surface:
        path = base / entry.path
        if entry.directory:
            if not path.is_dir():
                errors.append(f"Surface directory not found: {entry.path}")
        else:
            if not path.is_file():
                errors.append(f"Surface file not found: {entry.path}")

    if errors:
        if output == OutputFormat.json:
            output_result({"valid": False, "errors": errors}, output)
        else:
            typer.echo("Validation failed:")
            for e in errors:
                typer.echo(f"  - {e}")
            raise typer.Exit(1)
    else:
        if output == OutputFormat.json:
            output_result({"valid": True, "errors": []}, output)
        else:
            typer.echo("Validation passed.")
