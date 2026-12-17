"""Enforce the package layout, the layer dependency boundaries and the retired stack's absence.

Layers (each may import only the listed ``clo`` packages and modules):

- models/            -> models
- messages.py        -> models
- adapters/          -> adapters, models
- core/              -> core, adapters, models, messages, prompts
- cli/               -> anything

The Agent Framework, Azure and OpenAI client stack, ``clo.llm`` and ``clo.role_runner`` are
retired: nothing under ``src/``, ``tests/`` or ``examples/`` may import or patch them.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
SRC = ROOT / "src" / "clo"

ALLOWED: dict[str, set[str]] = {
    "models": {"models"},
    "messages": {"models"},
    "adapters": {"adapters", "models"},
    "core": {"core", "adapters", "models", "messages", "prompts"},
}

EXPECTED_ENTRIES = {
    "__init__.py",
    "adapters",
    "cli",
    "core",
    "messages.py",
    "models",
    "prompts",
    "py.typed",
}

RETIRED = re.compile(r"^(agent_framework\w*|azure|openai|clo\.llm|clo\.role_runner)(\.|$)")
RETIRED_DOTTED = re.compile(r"^(agent_framework\w*|azure|openai|clo\.llm|clo\.role_runner)\.")


def _parse(filepath: Path) -> ast.Module | None:
    try:
        return ast.parse(filepath.read_text(), filename=str(filepath))
    except SyntaxError:
        return None


def _imported_modules(tree: ast.Module) -> list[str]:
    """Every module name the file imports, including ``from clo import llm`` as ``clo.llm``."""
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.append(node.module)
            if node.module == "clo":
                names.extend(f"clo.{alias.name}" for alias in node.names)
    return names


def _clo_imports(filepath: Path) -> list[str]:
    tree = _parse(filepath)
    if tree is None:
        return []
    return [name for name in _imported_modules(tree) if name == "clo" or name.startswith("clo.")]


def _subpackage(import_path: str) -> str | None:
    parts = import_path.split(".")
    return parts[1] if len(parts) >= 2 else None


def _layer_files() -> list[tuple[str, Path]]:
    files: list[tuple[str, Path]] = []
    for layer in ("models", "adapters", "core"):
        files.extend((layer, f) for f in (SRC / layer).rglob("*.py"))
    files.append(("messages", SRC / "messages.py"))
    return files


def _collect_violations() -> list[tuple[str, str, str]]:
    """Return (layer, file, import) for every import outside the layer's allowed set."""
    violations: list[tuple[str, str, str]] = []
    for layer, pyfile in _layer_files():
        for imp in _clo_imports(pyfile):
            target = _subpackage(imp)
            if target and target not in ALLOWED[layer]:
                violations.append((layer, str(pyfile.relative_to(SRC)), imp))
    return violations


def _python_files() -> list[Path]:
    files: list[Path] = []
    for tree_root in (SRC, ROOT / "tests", ROOT / "examples"):
        files.extend(p for p in tree_root.rglob("*.py") if ".venv" not in p.parts)
    return files


def test_no_layer_boundary_violations() -> None:
    violations = _collect_violations()
    if not violations:
        return
    lines = [f"  {layer}/{file}: imports {imp}" for layer, file, imp in violations]
    pytest.fail(f"Layer boundary violations ({len(violations)}):\n" + "\n".join(lines))


def test_the_package_holds_only_the_loops_layers() -> None:
    entries = {p.name for p in SRC.iterdir() if p.name != "__pycache__"}
    assert entries == EXPECTED_ENTRIES


def test_nothing_imports_the_retired_stack() -> None:
    offenders = []
    for pyfile in _python_files():
        tree = _parse(pyfile)
        if tree is None:
            continue
        for name in _imported_modules(tree):
            if RETIRED.match(name):
                offenders.append(f"{pyfile.relative_to(ROOT)}: imports {name}")
    assert offenders == []


def test_nothing_patches_or_names_the_retired_stack_by_string() -> None:
    offenders = []
    for pyfile in _python_files():
        if pyfile == Path(__file__):
            continue
        tree = _parse(pyfile)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and RETIRED_DOTTED.match(node.value)
            ):
                offenders.append(f"{pyfile.relative_to(ROOT)}:{node.lineno}: {node.value}")
    assert offenders == []


if __name__ == "__main__":
    found = _collect_violations()
    if found:
        print(f"Found {len(found)} violation(s):")
        for layer, file, imp in found:
            print(f"  {layer}/{file}: imports {imp}")
        sys.exit(1)
    print("No layer boundary violations found.")
