from __future__ import annotations

from pathlib import Path

from agent_framework import Skill

from clo.core.proposer_precheck import is_path_in_surface
from clo.models.manifest import Manifest
from clo.role_runner import SkillSpec
from clo.skills._helper import ScriptEntry, build_skill, build_skill_specs

_DESCRIPTION = (
    "Write files within the optimization surface. "
    "Use to implement code changes proposed by the experiment plan."
)
_CONTENT = """\
Write files within the declared optimization surface in a worktree.

## Scripts

- `write_file` — Write content to a file (must be within the optimization surface)

## Rules

- Only files within the declared optimization surface can be written.
- Provide complete file contents — not diffs or patches.
- The worktree is an isolated copy; changes do not affect the main branch until committed.
"""


def write_file(worktree_path: str, file_path: str, content: str, manifest_json: str) -> str:
    import json

    manifest = Manifest.model_validate(json.loads(manifest_json))

    if not is_path_in_surface(file_path, manifest.surface):
        allowed_paths = [e.path for e in manifest.surface]
        return (
            f"Error: {file_path} is not within the optimization surface. Allowed: {allowed_paths}"
        )

    target = Path(worktree_path) / file_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
    return f"Written: {file_path} ({len(content)} bytes)"


def _writer_scripts(worktree_path: Path, manifest: Manifest) -> list[ScriptEntry]:
    manifest_json = manifest.model_dump_json()

    def _write(file_path: str, content: str) -> str:
        return write_file(str(worktree_path), file_path, content, manifest_json)

    return [("write_file", "Write a file in the surface", _write)]


def build_patch_writer(*, worktree_path: Path, manifest: Manifest) -> Skill:
    return build_skill(
        name="patch-writer",
        description=_DESCRIPTION,
        content=_CONTENT,
        scripts=_writer_scripts(worktree_path, manifest),
    )


def build_patch_writer_specs(*, worktree_path: Path, manifest: Manifest) -> list[SkillSpec]:
    return build_skill_specs(name="patch-writer", scripts=_writer_scripts(worktree_path, manifest))
