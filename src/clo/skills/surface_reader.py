from __future__ import annotations

from pathlib import Path

from agent_framework import Skill

from clo.core.proposer_precheck import is_path_in_surface
from clo.models.manifest import Manifest
from clo.role_runner import SkillSpec
from clo.skills._helper import ScriptEntry, build_skill, build_skill_specs

_DESCRIPTION = (
    "Read files within the optimization surface. "
    "Use to inspect current state of files that can be modified."
)
_CONTENT = """\
Read and list files within the declared optimization surface.

## Scripts

- `list_surfaces` — List all declared surface entries with their paths and kinds
- `read_file` — Read a file's content (must be within the optimization surface)
- `read_directory` — List files in a surface directory entry
"""


def list_surfaces(manifest_json: str) -> str:
    import json

    manifest = Manifest.model_validate(json.loads(manifest_json))
    lines = []
    for entry in manifest.surface:
        dir_marker = " [dir]" if entry.directory else ""
        desc = f" — {entry.description}" if entry.description else ""
        lines.append(f"- {entry.id} ({entry.kind}): {entry.path}{dir_marker}{desc}")
    return "\n".join(lines) if lines else "No surface entries declared."


def read_file(worktree_path: str, file_path: str, manifest_json: str) -> str:
    import json

    manifest = Manifest.model_validate(json.loads(manifest_json))

    if not is_path_in_surface(file_path, manifest.surface):
        return f"Error: {file_path} is not within the optimization surface."

    target = Path(worktree_path) / file_path
    if not target.exists():
        return f"Error: {file_path} does not exist."
    return target.read_text()


def read_directory(worktree_path: str, dir_path: str) -> str:
    target = Path(worktree_path) / dir_path
    if not target.exists():
        return f"Error: directory {dir_path} does not exist."
    if not target.is_dir():
        return f"Error: {dir_path} is not a directory."

    files = sorted(str(p.relative_to(target)) for p in target.rglob("*") if p.is_file())
    return "\n".join(files) if files else "Directory is empty."


def _surface_scripts(worktree_path: Path, manifest: Manifest) -> list[ScriptEntry]:
    manifest_json = manifest.model_dump_json()

    def _list() -> str:
        return list_surfaces(manifest_json)

    def _read(file_path: str) -> str:
        return read_file(str(worktree_path), file_path, manifest_json)

    def _dir(dir_path: str) -> str:
        return read_directory(str(worktree_path), dir_path)

    return [
        ("list_surfaces", "List surface entries", _list),
        ("read_file", "Read a file in the surface", _read),
        ("read_directory", "List files in a directory", _dir),
    ]


def build_surface_reader(*, worktree_path: Path, manifest: Manifest) -> Skill:
    return build_skill(
        name="surface-reader",
        description=_DESCRIPTION,
        content=_CONTENT,
        scripts=_surface_scripts(worktree_path, manifest),
    )


def build_surface_reader_specs(*, worktree_path: Path, manifest: Manifest) -> list[SkillSpec]:
    return build_skill_specs(
        name="surface-reader", scripts=_surface_scripts(worktree_path, manifest)
    )
