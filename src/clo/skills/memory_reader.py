from __future__ import annotations

from pathlib import Path

from agent_framework import Skill

from clo.core.git_ops import read_failed_directions, read_lessons
from clo.role_runner import SkillSpec
from clo.skills._helper import ScriptEntry, build_skill, build_skill_specs

_DESCRIPTION = (
    "Read accumulated lessons and failed directions from the memory files. "
    "Use to understand what approaches have worked or failed in past iterations."
)
_CONTENT = """\
Access the optimization memory — lessons learned and failed directions.

## Scripts

- `read_lessons` — Read all accumulated lessons
- `read_failed_directions` — Read all failed directions (approaches to avoid)
- `search_memory` — Search for specific topics in both lessons and failed directions
"""


def read_lessons_script(repo_path: str) -> str:
    content = read_lessons(Path(repo_path))
    return content if content.strip() else "No lessons recorded yet."


def read_failed_directions_script(repo_path: str) -> str:
    content = read_failed_directions(Path(repo_path))
    return content if content.strip() else "No failed directions recorded yet."


def search_memory(repo_path: str, query: str) -> str:
    lessons = read_lessons(Path(repo_path))
    failed = read_failed_directions(Path(repo_path))

    results = []
    query_lower = query.lower()

    for line in lessons.splitlines():
        if query_lower in line.lower():
            results.append(f"[lesson] {line.strip()}")
    for line in failed.splitlines():
        if query_lower in line.lower():
            results.append(f"[failed] {line.strip()}")

    return "\n".join(results) if results else f"No memory entries matching '{query}'."


def _memory_scripts(repo_path: Path) -> list[ScriptEntry]:
    def _lessons() -> str:
        return read_lessons_script(str(repo_path))

    def _failed() -> str:
        return read_failed_directions_script(str(repo_path))

    def _search(query: str) -> str:
        return search_memory(str(repo_path), query)

    return [
        ("read_lessons", "Read all accumulated lessons", _lessons),
        ("read_failed_directions", "Read all failed directions", _failed),
        ("search_memory", "Search for a keyword in memory", _search),
    ]


def build_memory_reader(*, repo_path: Path) -> Skill:
    return build_skill(
        name="memory-reader",
        description=_DESCRIPTION,
        content=_CONTENT,
        scripts=_memory_scripts(repo_path),
    )


def build_memory_reader_specs(*, repo_path: Path) -> list[SkillSpec]:
    return build_skill_specs(name="memory-reader", scripts=_memory_scripts(repo_path))
