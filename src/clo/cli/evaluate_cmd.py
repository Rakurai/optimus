from __future__ import annotations

from pathlib import Path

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
    SecretsError,
    check_declarations,
    policy_optimizer,
    resolve_environments,
)
from clo.models.evaluation import ExecutionConfig


@app.command()
def evaluate(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Run the evaluator against current plugin state (no git ops)."""
    base = Path(get_plugin_dir(plugin_dir))

    try:
        ctx = PluginContext.load_manifest_only(base)
    except PluginError as e:
        output_error(e.code, e.message, output)
        return

    try:
        adapter = load_adapter(ctx.manifest)
    except AdapterLoadError as e:
        output_error("ADAPTER_LOAD_FAILED", str(e), output)
        return
    try:
        check_declarations(ctx.manifest, policy_optimizer(ctx.paths.policy))
        environments = resolve_environments(ctx.manifest, standalone=True)
    except DeclarationError as e:
        output_error(e.code, e.message, output, {"problems": e.problems})
        return
    except SecretsError as e:
        output_error("SECRETS_MISSING", str(e), output)
        return
    config = ExecutionConfig(
        policy_path=ctx.paths.policy,
        trace_dir=ctx.paths.trace_dir,
        project_dir=base,
        env=environments.runner,
    )
    runner_output = adapter.run(base, ctx.manifest, config)
    result = adapter.evaluate(
        runner_output, base, ctx.manifest, config.model_copy(update={"env": environments.evaluator})
    )
    output_result(result, output)
