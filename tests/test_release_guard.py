"""Release is the only path for feedback (slice: invalid structured output; R3).

``Released`` is the one type ``Conversation.send`` accepts, and it is constructed only in
``src/clo/core/release.py``. A static scan of the source tree fails when any other module
constructs, copies into, or subclasses it, so no caller can hand the conversation text that did not
pass through ``release``. The scan is checked against a stand-in so a guard that matches nothing
cannot pass silently.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
RELEASE_MODULE = SRC / "clo" / "core" / "release.py"
BUILDERS = {"model_construct", "model_validate", "model_validate_json", "construct", "copy"}


def _mentions_released(node: ast.expr) -> bool:
    return (isinstance(node, ast.Name) and node.id == "Released") or (
        isinstance(node, ast.Attribute) and node.attr == "Released"
    )


def _constructions(root: Path, *, allowed: Path | None) -> list[str]:
    """Every place under ``root`` that makes a ``Released`` other than in ``allowed``."""
    found: list[str] = []
    for path in sorted(root.rglob("*.py")):
        if path == allowed:
            continue
        for node in ast.walk(ast.parse(path.read_text("utf-8"), filename=str(path))):
            where = f"{path}:{getattr(node, 'lineno', 0)}"
            if isinstance(node, ast.Call):
                func = node.func
                direct = _mentions_released(func)
                via_builder = (
                    isinstance(func, ast.Attribute)
                    and func.attr in BUILDERS
                    and _mentions_released(func.value)
                )
                if direct or via_builder:
                    found.append(where)
            elif isinstance(node, ast.ClassDef) and any(_mentions_released(b) for b in node.bases):
                found.append(where)
    return found


def test_released_is_constructed_only_in_the_release_module() -> None:
    assert RELEASE_MODULE.is_file()

    assert _constructions(SRC, allowed=RELEASE_MODULE) == []


def test_the_release_module_does_construct_it() -> None:
    """The guard has something to find: the allowed module is the one place that builds it."""
    assert _constructions(SRC, allowed=None) != []


def test_a_stand_in_construction_outside_the_release_module_is_found(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("from clo.core.release import Released\nx = Released(kind='k', text='t')\n")
    (tmp_path / "b.py").write_text("import clo.core.release as r\ny = r.Released.model_construct(text='t')\n")
    (tmp_path / "c.py").write_text("from clo.core.release import Released\nclass Fake(Released): ...\n")
    (tmp_path / "d.py").write_text("from clo.core.release import release\nz = release(object())\n")

    found = _constructions(tmp_path, allowed=None)

    assert sorted(Path(f).name.split(":")[0] for f in found) == ["a.py", "b.py", "c.py"]
