"""SDK edit access to the declared surface."""

from __future__ import annotations

from pathlib import Path

from clo.core.permission_scope import scope_rules
from clo.models.manifest import SurfaceEntry

WT = Path("/work/tree")


def _dir_entry(path: str = "plugin/prompts") -> SurfaceEntry:
    return SurfaceEntry(id="prompts", kind="prompt", path=path, directory=True)


def test_edits_to_the_surface_stay_allowed() -> None:
    assert "Edit(//work/tree/plugin/prompts/**)" in scope_rules(WT, [_dir_entry()], []).allow
