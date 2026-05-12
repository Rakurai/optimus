from __future__ import annotations

from pathlib import Path

from agent_framework import Skill

from clo.models.manifest import Manifest

patch_writer = Skill(
    name="patch-writer",
    description=(
        "Write files within the optimization surface. "
        "Use to implement code changes proposed by the experiment plan."
    ),
    content="""\
Write files within the declared optimization surface in a worktree.

## Scripts

- `write_file` — Write content to a file (must be within the optimization surface)

## Rules

- Only files within the declared optimization surface can be written.
- Provide complete file contents — not diffs or patches.
- The worktree is an isolated copy; changes do not affect the main branch until committed.
""",
)


@patch_writer.script(
    name="write_file",
    description="Write content to a file within the optimization surface",
)
def write_file(worktree_path: str, file_path: str, content: str, manifest_json: str) -> str:
    import json

    manifest = Manifest.model_validate(json.loads(manifest_json))

    allowed_paths: list[str] = []
    for entry in manifest.surface:
        if entry.directory:
            allowed_paths.append(entry.path.rstrip("/") + "/")
        else:
            allowed_paths.append(entry.path)

    in_surface = False
    for allowed in allowed_paths:
        if allowed.endswith("/"):
            if file_path.startswith(allowed):
                in_surface = True
                break
        elif file_path == allowed:
            in_surface = True
            break

    if not in_surface:
        return (
            f"Error: {file_path} is not within the optimization surface. Allowed: {allowed_paths}"
        )

    target = Path(worktree_path) / file_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
    return f"Written: {file_path} ({len(content)} bytes)"
