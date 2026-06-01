from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, output_result


@app.command()
def scaffold(
    name: Annotated[str, typer.Argument(help="Plugin name")],
    runtime: Annotated[str, typer.Option("--runtime", "-r", help="Runtime type")] = "cli",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Scaffold a CLI-subprocess plugin (``clo/runner.py`` + ``clo/evaluator.py``).

    Generates the plugin layout that :class:`~clo.adapters.cli_subprocess.CLISubprocessAdapter`
    consumes — the framework's built-in adapter, used when ``manifest.platform``
    is unset. Adapters with their own plugin layout (e.g. comfy-opt) ship their
    own scaffolder.
    """
    base = Path.cwd() / name
    base.mkdir(exist_ok=True)

    plugin_dir = base / "plugin"
    plugin_dir.mkdir(exist_ok=True)
    (plugin_dir / "prompts").mkdir(exist_ok=True)
    (plugin_dir / "config").mkdir(exist_ok=True)
    (plugin_dir / "schemas").mkdir(exist_ok=True)

    (plugin_dir / "run.py").write_text(
        '"""Example plugin entrypoint."""\nimport json\nimport sys\n\n\n'
        "def main() -> None:\n"
        "    data = json.load(sys.stdin)\n"
        "    # TODO: implement plugin logic\n"
        "    print(json.dumps(data))\n\n\n"
        'if __name__ == "__main__":\n    main()\n'
    )
    (plugin_dir / "prompts" / "main.md").write_text(
        "# Main Prompt\n\nExtract fields from the input.\n"
    )
    (plugin_dir / "config" / "runtime.json").write_text('{"temperature": 0.7}\n')
    (plugin_dir / "schemas" / "input.schema.json").write_text(
        json.dumps({"type": "object", "properties": {"text": {"type": "string"}}}, indent=2) + "\n"
    )
    (plugin_dir / "schemas" / "output.schema.json").write_text(
        json.dumps({"type": "object", "properties": {"result": {"type": "string"}}}, indent=2)
        + "\n"
    )

    clo_dir = base / "clo"
    clo_dir.mkdir(exist_ok=True)
    (clo_dir / "memory").mkdir(exist_ok=True)

    manifest = {
        "id": name,
        "name": name,
        "runtime": {"type": runtime, "entrypoint": "python plugin/run.py"},
        "contracts": {
            "input_schema": "plugin/schemas/input.schema.json",
            "output_schema": "plugin/schemas/output.schema.json",
        },
        "evaluation": {"evaluator": "clo/evaluator.py"},
        "surface": [
            {
                "id": "prompt.main",
                "kind": "prompt",
                "path": "plugin/prompts/main.md",
                "description": "Main prompt",
            },
            {
                "id": "config.runtime",
                "kind": "json_config",
                "path": "plugin/config/runtime.json",
                "description": "Runtime config",
            },
        ],
        "secrets": {"required": [], "optional": []},
    }
    (clo_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

    (clo_dir / "policy.yaml").write_text(
        "objective:\n  primary_metric: accuracy\n  direction: maximize\n\n"
        "stop_conditions:\n  max_iterations: 20\n"
    )

    (clo_dir / "evaluator.py").write_text(
        '"""Example evaluator."""\nimport argparse\nimport json\n\n\n'
        "def main() -> None:\n"
        "    parser = argparse.ArgumentParser()\n"
        '    parser.add_argument("--plugin-dir", required=True)\n'
        '    parser.add_argument("--manifest", required=True)\n'
        '    parser.add_argument("--policy", required=True)\n'
        '    parser.add_argument("--trace-dir", required=True)\n'
        "    args = parser.parse_args()\n\n"
        '    result = {"aggregate_metrics": {"accuracy": 0.5}, "passed": True}\n'
        "    print(json.dumps(result))\n\n\n"
        'if __name__ == "__main__":\n    main()\n'
    )

    if output == OutputFormat.json:
        output_result({"scaffolded": True, "path": str(base)}, output)
    else:
        typer.echo(f"Scaffolded plugin at {base}")
