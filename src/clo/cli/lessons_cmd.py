from __future__ import annotations

from pathlib import Path

import typer

from clo.cli.app import (
    OutputFormat,
    OutputOption,
    PluginDirOption,
    app,
    get_plugin_dir,
    output_result,
)
from clo.core.git_ops import read_failed_directions, read_lessons


@app.command()
def lessons(
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Display memory files (lessons and failed directions)."""
    base = Path(get_plugin_dir(plugin_dir))

    lessons_text = read_lessons(base)
    failed_text = read_failed_directions(base)

    if output == OutputFormat.json:
        output_result(
            {
                "lessons": lessons_text,
                "failed_directions": failed_text,
            },
            output,
        )
    else:
        if lessons_text:
            typer.echo("=== Lessons ===")
            typer.echo(lessons_text)
        if failed_text:
            typer.echo("=== Failed Directions ===")
            typer.echo(failed_text)
        if not lessons_text and not failed_text:
            typer.echo("No memory files found.")
