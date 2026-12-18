from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, output_result
from clo.cli.plugin_templates import write_plugin_scripts


@app.command()
def scaffold(
    name: Annotated[str, typer.Argument(help="Plugin name")],
    runtime: Annotated[str, typer.Option("--runtime", "-r", help="Runtime type")] = "cli",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Scaffold a CLI-subprocess plugin (``clo/runner.py`` + ``clo/evaluator.py``).

    Generates the plugin layout that :class:`~clo.adapters.cli_subprocess.CLISubprocessAdapter`
    consumes, the built-in adapter used when ``manifest.platform`` is unset. Adapters with their
    own plugin layout ship their own scaffolder.
    """
    base = Path.cwd() / name
    base.mkdir(exist_ok=True)

    plugin_dir = base / "plugin"
    plugin_dir.mkdir(exist_ok=True)
    (plugin_dir / "prompts").mkdir(exist_ok=True)
    (plugin_dir / "config").mkdir(exist_ok=True)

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

    clo_dir = base / "clo"
    clo_dir.mkdir(exist_ok=True)

    manifest = {
        "id": name,
        "name": name,
        "runtime": {"type": runtime, "entrypoint": "python plugin/run.py"},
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

    write_plugin_scripts(clo_dir)

    if output == OutputFormat.json:
        output_result({"scaffolded": True, "path": str(base)}, output)
    else:
        typer.echo(f"Scaffolded plugin at {base}")
