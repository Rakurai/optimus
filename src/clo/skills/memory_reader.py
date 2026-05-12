from __future__ import annotations

from pathlib import Path

from agent_framework import Skill

from clo.core.git_ops import read_failed_directions, read_lessons

memory_reader = Skill(
    name="memory-reader",
    description=(
        "Read accumulated lessons and failed directions from the memory files. "
        "Use to understand what approaches have worked or failed in past iterations."
    ),
    content="""\
Access the optimization memory — lessons learned and failed directions.

## Scripts

- `read_lessons` — Read all accumulated lessons
- `read_failed_directions` — Read all failed directions (approaches to avoid)
- `search_memory` — Search for specific topics in both lessons and failed directions
""",
)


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


memory_reader.script(name="read_lessons", description="Read all accumulated lessons")(
    read_lessons_script
)
memory_reader.script(name="read_failed_directions", description="Read all failed directions")(
    read_failed_directions_script
)
memory_reader.script(name="search_memory", description="Search for a keyword in memory")(
    search_memory
)


def build_memory_reader(*, repo_path: Path) -> Skill:
    skill = Skill(
        name="memory-reader",
        description=memory_reader.description,
        content=memory_reader.content,
    )

    @skill.script(name="read_lessons", description="Read all accumulated lessons")
    def _lessons() -> str:
        return read_lessons_script(str(repo_path))

    @skill.script(name="read_failed_directions", description="Read all failed directions")
    def _failed() -> str:
        return read_failed_directions_script(str(repo_path))

    @skill.script(name="search_memory", description="Search for a keyword in memory")
    def _search(query: str) -> str:
        return search_memory(str(repo_path), query)

    return skill
