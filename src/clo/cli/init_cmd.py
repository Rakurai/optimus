from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, PluginDirOption, app, get_plugin_dir, output_result


@app.command()
def init(
    runtime: Annotated[str, typer.Option("--runtime", "-r", help="Runtime type")] = "cli",
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Initialize clo/ directory for an existing plugin."""
    base = Path(get_plugin_dir(plugin_dir))
    clo_dir = base / "clo"
    clo_dir.mkdir(exist_ok=True)
    (clo_dir / "memory").mkdir(exist_ok=True)

    manifest = {
        "id": base.name,
        "name": base.name,
        "runtime": {"type": runtime, "entrypoint": f"python plugin/run.py"},
        "evaluation": {"evaluator": "clo/evaluator.py"},
        "surface": [],
        "contracts": {},
        "secrets": {"required": [], "optional": []},
    }

    manifest_path = clo_dir / "manifest.json"
    if not manifest_path.exists():
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")

    policy_path = clo_dir / "policy.yaml"
    if not policy_path.exists():
        policy_path.write_text(
            "objective:\n  primary_metric: accuracy\n  direction: maximize\n\n"
            "promotion:\n  mode: constrained_objective\n  min_improvement: 0.01\n\n"
            "stop_conditions:\n  max_iterations: 20\n"
        )

    evaluator_path = clo_dir / "evaluator.py"
    if not evaluator_path.exists():
        evaluator_path.write_text(
            '"""Evaluator template. Implement your evaluation logic here."""\n'
            "import argparse\nimport json\n\n\n"
            "def main() -> None:\n"
            '    parser = argparse.ArgumentParser()\n'
            '    parser.add_argument("--plugin-dir", required=True)\n'
            '    parser.add_argument("--manifest", required=True)\n'
            '    parser.add_argument("--policy", required=True)\n'
            '    parser.add_argument("--trace-dir", required=True)\n'
            "    args = parser.parse_args()\n\n"
            "    # TODO: implement evaluation logic\n"
            '    result = {"aggregate_metrics": {"accuracy": 0.0}, "passed": True}\n'
            "    print(json.dumps(result))\n\n\n"
            'if __name__ == "__main__":\n'
            "    main()\n"
        )

    if output == OutputFormat.json:
        output_result({"initialized": True, "path": str(clo_dir)}, output)
    else:
        typer.echo(f"Initialized clo/ at {clo_dir}")
