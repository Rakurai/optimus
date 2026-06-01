"""Enforce layer dependency boundaries.

Rules (from AGENTS.md):
- models/     → stdlib + third-party only (no clo.*)
- core/       → models, workflow (not agents, skills, cli)
- adapters/   → models only (not agents, skills, workflow, cli)
- skills/     → models, core (not agents, workflow, cli)
- agents/     → models, core, skills, llm (not workflow, cli)
- workflow/   → anything except cli
- cli/        → anything
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).parent.parent / "src" / "clo"

# layer name → set of clo sub-packages it must NOT import
FORBIDDEN: dict[str, set[str]] = {
    "models": {"core", "adapters", "agents", "skills", "workflow", "cli", "llm", "role_runner"},
    "core": {"agents", "skills", "cli"},
    "adapters": {"agents", "skills", "workflow", "cli"},
    "skills": {"agents", "workflow", "cli"},
    "agents": {"workflow", "cli"},
    "workflow": {"cli"},
    # cli may import anything
}


def _collect_clo_imports(filepath: Path) -> list[str]:
    """Return all 'clo.xxx' import targets from a Python file."""
    try:
        tree = ast.parse(filepath.read_text(), filename=str(filepath))
    except SyntaxError:
        return []

    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("clo."):
                    imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.module.startswith("clo."):
                imports.append(node.module)
    return imports


def _subpackage(import_path: str) -> str | None:
    """Extract the clo sub-package from an import like 'clo.core.git_ops' → 'core'."""
    parts = import_path.split(".")
    if len(parts) < 2:
        return None
    return parts[1]


def _collect_violations() -> list[tuple[str, str, str, str]]:
    """Return list of (layer, file, import, forbidden_target) violations."""
    violations: list[tuple[str, str, str, str]] = []

    for layer, forbidden in FORBIDDEN.items():
        layer_dir = SRC / layer
        if not layer_dir.is_dir():
            continue

        for pyfile in layer_dir.rglob("*.py"):
            rel = pyfile.relative_to(SRC)
            for imp in _collect_clo_imports(pyfile):
                target = _subpackage(imp)
                if target and target in forbidden:
                    violations.append((layer, str(rel), imp, target))

    # Also check top-level peer modules (llm.py, role_runner.py) — same
    # rules as core: must not import from agents/skills/workflow/cli.
    for top_level in ("llm", "role_runner"):
        f = SRC / f"{top_level}.py"
        if not f.exists():
            continue
        for imp in _collect_clo_imports(f):
            target = _subpackage(imp)
            if target and target in {"agents", "skills", "workflow", "cli"}:
                violations.append((top_level, f"{top_level}.py", imp, target))

    return violations


@pytest.fixture(scope="module")
def violations() -> list[tuple[str, str, str, str]]:
    return _collect_violations()


def test_no_layer_boundary_violations(violations: list[tuple[str, str, str, str]]) -> None:
    if not violations:
        return
    lines = [
        f"  {layer}/{file}: imports {imp} (forbidden: {target})"
        for layer, file, imp, target in violations
    ]
    pytest.fail(f"Layer boundary violations ({len(violations)}):\n" + "\n".join(lines))


if __name__ == "__main__":
    vs = _collect_violations()
    if vs:
        print(f"Found {len(vs)} violation(s):")
        for layer, file, imp, target in vs:
            print(f"  {layer}/{file}: imports {imp} (forbidden: {target})")
        sys.exit(1)
    else:
        print("No layer boundary violations found.")
