"""Enforce the layer dependency boundaries.

Layers (each may import only the listed ``clo`` packages):

- models/   -> models
- adapters/ -> adapters, models
- core/     -> core, adapters, models, prompts
- cli/      -> anything
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).parent.parent / "src" / "clo"

ALLOWED: dict[str, set[str]] = {
    "models": {"models"},
    "adapters": {"adapters", "models"},
    "core": {"core", "adapters", "models", "prompts"},
}


def _clo_imports(filepath: Path) -> list[str]:
    names: list[str] = []
    for node in ast.walk(ast.parse(filepath.read_text())):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
    return [name for name in names if name == "clo" or name.startswith("clo.")]


def test_no_layer_boundary_violations() -> None:
    violations = [
        f"{layer}/{pyfile.relative_to(SRC / layer)}: imports {imp}"
        for layer, allowed in ALLOWED.items()
        for pyfile in (SRC / layer).rglob("*.py")
        for imp in _clo_imports(pyfile)
        if imp.split(".")[1] not in allowed
    ]
    assert violations == []
