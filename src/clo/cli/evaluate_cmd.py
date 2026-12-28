from __future__ import annotations

from pathlib import Path

from clo.adapters.base_adapter import PlatformFailure, evaluate_checked, platform_call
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
from clo.models.evaluation import ExecutionConfig


@app.command()
def evaluate(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Run the plugin and score it once, as the working tree is now.

    Needs no optimizer credential or experiment commit. The plugin may need its own values.

    Any media the plugin writes stays.

    Exits nonzero when the runner or the evaluator fails.

    A usable run the evaluator marks unjudged succeeds with its media and no score.
    """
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
    if missing := ctx.manifest.secrets.missing():
        output_error(
            "SECRETS_MISSING", f"Missing required environment variables: {', '.join(missing)}", output
        )
        return
    config = ExecutionConfig(
        policy_path=ctx.paths.policy,
        trace_dir=ctx.paths.trace_dir,
        project_dir=base,
    )
    try:
        runner_output = platform_call(
            PlatformFailure, "runner", None, adapter.run, base, ctx.manifest, config
        )
        comparable = platform_call(
            PlatformFailure, "runner", None, adapter.has_comparable_output, runner_output
        )
        if not comparable:
            cause = platform_call(
                PlatformFailure, "runner", None, adapter.describe_runner_output, runner_output
            )
            output_error(
                "RUN_FAILED", f"The runner produced no comparable output\n{cause}", output
            )
        result = evaluate_checked(
            adapter,
            runner_output,
            base,
            ctx.manifest,
            config,
            None,
        )
    except PlatformFailure as e:
        output_error(e.code, e.message, output)
    if result.judgment is None and not result.aggregate_metrics:
        output_error(
            "NO_MEASUREMENT",
            "The evaluator reported no usable metric and did not mark the output unjudged",
            output,
            {"unusable_metrics": result.unusable_metrics},
        )
    output_result(result, output)
