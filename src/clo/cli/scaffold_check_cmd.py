from __future__ import annotations

from pathlib import Path

import typer

from clo.adapters.registry import AdapterLoadError, load_adapter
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
from clo.core.secrets import (
    DeclarationError,
    check_declarations,
    policy_optimizer,
    scaffold_environment,
)


@app.command(name="scaffold-check")
def scaffold_check(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Check the plugin's layout: manifest, surface, runner, evaluator, policy and secrets.

    Loads the manifest's adapter and calls its scaffold check.

    A platform adapter may probe its platform there and so need endpoint access.

    Makes no model call.

    Exits 1 and lists the problems found when the layout is invalid, in text and in JSON.
    """
    base = Path(get_plugin_dir(plugin_dir))
    errors: list[str] = []

    try:
        ctx = PluginContext.load(base)
    except PluginError as e:
        if e.code in {"MANIFEST_NOT_FOUND", "MANIFEST_INVALID"}:
            output_error(e.code, e.message, output)
            return
        errors.append(e.message)
        # Policy failed but we still need manifest for adapter/surface checks
        try:
            ctx = PluginContext.load_manifest_only(base)
        except PluginError as e2:
            output_error(e2.code, e2.message, output)
            return

    try:
        adapter = load_adapter(ctx.manifest, ctx.policy)
    except AdapterLoadError as e:
        output_error("ADAPTER_LOAD_FAILED", str(e), output)
        return
    try:
        check_declarations(ctx.manifest, policy_optimizer(ctx.paths.policy))
    except DeclarationError as e:
        errors.extend(e.problems)
    else:
        adapter_errors = adapter.scaffold_check(base, ctx.manifest, scaffold_environment(ctx.manifest))
        errors.extend(e.message for e in adapter_errors)

    for entry in ctx.manifest.surface:
        path = base / entry.path
        if entry.directory:
            if not path.is_dir():
                errors.append(f"Surface directory not found: {entry.path}")
        elif not path.is_file():
            errors.append(f"Surface file not found: {entry.path}")

    if errors:
        if output == OutputFormat.json:
            output_result({"valid": False, "errors": errors}, output)
            output_error("SCAFFOLD_INVALID", "; ".join(errors), output, {"errors": errors})
        typer.echo("Scaffold check failed:")
        for err in errors:
            typer.echo(f"  - {err}")
        raise typer.Exit(1)
    elif output == OutputFormat.json:
        output_result({"valid": True, "errors": []}, output)
    else:
        typer.echo("Scaffold check passed.")
