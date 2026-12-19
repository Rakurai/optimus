from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from clo.adapters.base_adapter import PlatformFailure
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
from clo.core.git_ops import GitError
from clo.core.plugin_context import PluginError
from clo.core.project_start import start_project


@app.command(name="start")
def start_cmd(
    platform: Annotated[str, typer.Option("--platform", help="Registered platform to start on")],
    project: Annotated[str, typer.Option("--project", help="Name of the new project")],
    plugin_dir: PluginDirOption = "",
    output: OutputOption = OutputFormat.text,
) -> None:
    """Start an empty project: one setup commit on main holding only the platform's manifest.

    The platform supplies the manifest. The setup commit is not a card. A refusal exits 1 and
    leaves the directory as it was; an existing repository is never touched.
    """
    root = Path(get_plugin_dir(plugin_dir))
    try:
        started = start_project(root, platform, project, load_adapter)
    except (PluginError, PlatformFailure) as e:
        output_error(e.code, e.message, output)
        return
    except AdapterLoadError as e:
        output_error("ADAPTER_LOAD_FAILED", str(e), output)
        return
    except GitError as e:
        output_error("GIT_FAILED", str(e), output)
        return
    if output == OutputFormat.json:
        output_result(
            {"commit": started.commit, "platform": started.platform, "project": started.project},
            output,
        )
    else:
        typer.echo(
            f"Started project {started.project} on platform {started.platform} "
            f"at commit {started.commit}"
        )
