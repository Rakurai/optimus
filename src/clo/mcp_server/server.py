from __future__ import annotations

import json
import subprocess
from pathlib import Path

from fastmcp import FastMCP

mcp = FastMCP("clo-experiment-history")


def _run_clo(*args: str, plugin_dir: str | None = None) -> str:
    cmd = ["clo", *args, "--output", "json"]
    if plugin_dir:
        cmd.extend(["--plugin-dir", plugin_dir])
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"clo command failed: {result.stderr.strip()}")
    return result.stdout.strip()


@mcp.tool()
def get_experiment_history(plugin_dir: str | None = None) -> str:
    """Get parsed list of all experiments on the latest run branch."""
    return _run_clo("history", plugin_dir=plugin_dir)


@mcp.tool()
def get_experiment_details(experiment_id: str, plugin_dir: str | None = None) -> str:
    """Get one experiment's full parsed commit: message fields + diff."""
    return _run_clo("show", experiment_id, plugin_dir=plugin_dir)


@mcp.tool()
def get_run_state(plugin_dir: str | None = None) -> str:
    """Get run state: status, current best, iteration count, stop condition proximity."""
    return _run_clo("status", plugin_dir=plugin_dir)


@mcp.tool()
def get_lessons(plugin_dir: str | None = None) -> str:
    """Get memory docs: lessons and failed directions."""
    return _run_clo("lessons", plugin_dir=plugin_dir)
