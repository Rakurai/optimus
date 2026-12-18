from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated

import typer

from clo.cli.app import OutputFormat, OutputOption, app, output_error, output_result
from clo.cli.plugin_templates import PLUGIN_SCRIPTS


def _conflicts(base: Path, files: dict[str, str]) -> list[str]:
    """Paths a scaffold would clobber or cannot create, dangling symlinks included."""
    found: list[str] = []
    for rel in files:
        target = base / rel
        if os.path.lexists(target):
            found.append(rel)
            continue
        for parent in target.parents:
            if parent == base.parent:
                break
            if os.path.lexists(parent) and not parent.is_dir():
                found.append(str(parent.relative_to(base.parent)))
                break
    return list(dict.fromkeys(found))


@app.command()
def scaffold(
    name: Annotated[str, typer.Argument(help="Plugin name")],
    runtime: Annotated[str, typer.Option("--runtime", "-r", help="Runtime label recorded in the manifest")] = "cli",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Scaffold a new plugin in ./NAME with the built-in runner and evaluator layout.

    Creates plugin code, a prompt and a config as the surface, plus the manifest, policy, runner
    and evaluator.

    The evaluator's accuracy is a placeholder echo check. Replace it with your own score.

    Refuses and writes nothing when any destination path already exists.
    """
    base = Path.cwd() / name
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
    files = {
        "plugin/run.py": (
            '"""Example plugin entrypoint."""\nimport json\nimport sys\n\n\n'
            "def main() -> None:\n"
            "    data = json.load(sys.stdin)\n"
            "    # TODO: implement plugin logic\n"
            "    print(json.dumps(data))\n\n\n"
            'if __name__ == "__main__":\n    main()\n'
        ),
        "plugin/prompts/main.md": "# Main Prompt\n\nExtract fields from the input.\n",
        "plugin/config/runtime.json": '{"temperature": 0.7}\n',
        "clo/manifest.json": json.dumps(manifest, indent=2) + "\n",
        "clo/policy.yaml": (
            "objective:\n  primary_metric: accuracy\n  direction: maximize\n\n"
            "stop_conditions:\n  max_iterations: 20\n"
        ),
        **{f"clo/{script}": text for script, text in PLUGIN_SCRIPTS.items()},
    }

    conflicts = _conflicts(base, files)
    if conflicts:
        output_error(
            "SCAFFOLD_CONFLICT",
            f"Refusing to scaffold over existing paths, nothing written: {', '.join(conflicts)}",
            output,
            {"paths": conflicts},
        )

    for rel, text in files.items():
        target = base / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    if output == OutputFormat.json:
        output_result({"scaffolded": True, "path": str(base)}, output)
    else:
        typer.echo(f"Scaffolded plugin at {base}")
