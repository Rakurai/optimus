from __future__ import annotations

from pathlib import Path

import typer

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
from clo.core.plugin_context import PluginContext, PluginError


@app.command()
def validate(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Check manifest, surface, evaluator, policy, secrets."""
    base = Path(get_plugin_dir(plugin_dir))
    errors: list[str] = []

    try:
        ctx = PluginContext.load(base)
    except PluginError as e:
        if e.code == "MANIFEST_NOT_FOUND" or e.code == "MANIFEST_INVALID":
            output_error(e.code, e.message, output)
            return
        errors.append(e.message)
        # Policy failed but we still need manifest for adapter/surface checks
        try:
            ctx = PluginContext.load_manifest_only(base)
        except PluginError as e2:
            output_error(e2.code, e2.message, output)
            return

    adapter = CLIProcessAdapter()
    adapter_errors = adapter.validate(base, ctx.manifest)
    errors.extend(e.message for e in adapter_errors)

    for entry in ctx.manifest.surface:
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
