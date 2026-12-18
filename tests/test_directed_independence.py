"""The exact-edit path shares no code with the search loop.

Directed execution uses the execution-only authority of its own package. It may reuse Git
plumbing, plugin loading and adapter resolution, but nothing that holds the conversation, the
Check stage, scoring, lessons, endpoints, audit or search records. A scan of imports enforces
that, as ``tests/test_layer_boundaries.py`` does for layers.
"""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE = Path(__file__).parent.parent / "src" / "clo" / "core" / "directed"

SEARCH_ONLY = (
    "claude_agent_sdk",
    "clo.core.audit",
    "clo.core.conversation",
    "clo.core.endpoint",
    "clo.core.experiment_history",
    "clo.core.iteration",
    "clo.core.permission_scope",
    "clo.core.release",
    "clo.core.run_loop",
    "clo.core.stop_check",
    "clo.models.conversation",
    "clo.models.experiment",
)


def _imports(path: Path) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
            names.extend(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def test_directed_modules_exist_and_import_nothing_from_search() -> None:
    modules = sorted(PACKAGE.rglob("*.py")) if PACKAGE.is_dir() else []

    assert modules, "directed execution has its own package under src/clo/core/directed"
    violations = [
        f"{module.relative_to(PACKAGE)}: imports {name}"
        for module in modules
        for name in _imports(module)
        if any(name == banned or name.startswith(banned + ".") for banned in SEARCH_ONLY)
    ]
    assert violations == []
