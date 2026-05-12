from __future__ import annotations

from pathlib import Path

from agent_framework import Skill

from clo.models.manifest import Manifest

surface_reader = Skill(
    name="surface-reader",
    description=(
        "Read files within the optimization surface. "
        "Use to inspect current state of files that can be modified."
    ),
    content="""\
Read and list files within the declared optimization surface.

## Scripts

- `list_surfaces` — List all declared surface entries with their paths and kinds
- `read_file` — Read a file's content (must be within the optimization surface)
- `read_directory` — List files in a surface directory entry
""",
)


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

    allowed_paths = set()
    for entry in manifest.surface:
        if entry.directory:
            allowed_paths.add(entry.path.rstrip("/") + "/")
        else:
            allowed_paths.add(entry.path)

    in_surface = False
    for allowed in allowed_paths:
        if allowed.endswith("/"):
            if file_path.startswith(allowed) or file_path == allowed.rstrip("/"):
                in_surface = True
                break
        elif file_path == allowed:
            in_surface = True
            break

    if not in_surface:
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


surface_reader.script(name="list_surfaces", description="List surface entries")(list_surfaces)
surface_reader.script(name="read_file", description="Read a file in the surface")(read_file)
surface_reader.script(name="read_directory", description="List files in a directory")(
    read_directory
)


def build_surface_reader(*, worktree_path: Path, manifest: Manifest) -> Skill:
    manifest_json = manifest.model_dump_json()
    skill = Skill(
        name="surface-reader",
        description=surface_reader.description,
        content=surface_reader.content,
    )

    @skill.script(name="list_surfaces", description="List surface entries")
    def _list() -> str:
        return list_surfaces(manifest_json)

    @skill.script(name="read_file", description="Read a file in the surface")
    def _read(file_path: str) -> str:
        return read_file(str(worktree_path), file_path, manifest_json)

    @skill.script(name="read_directory", description="List files in a directory")
    def _dir(dir_path: str) -> str:
        return read_directory(str(worktree_path), dir_path)

    return skill
