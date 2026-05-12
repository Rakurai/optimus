from __future__ import annotations

from pathlib import Path

from clo.models.agents import Lesson, FailedDirection, MemoryUpdate


LESSONS_FILE = "clo/memory/lessons.md"
FAILED_DIRECTIONS_FILE = "clo/memory/failed_directions.md"


def read_lessons(repo_path: Path) -> str:
    path = repo_path / LESSONS_FILE
    if path.exists():
        return path.read_text()
    return ""


def read_failed_directions(repo_path: Path) -> str:
    path = repo_path / FAILED_DIRECTIONS_FILE
    if path.exists():
        return path.read_text()
    return ""


def append_lessons(repo_path: Path, lessons: list[Lesson]) -> None:
    if not lessons:
        return
    path = repo_path / LESSONS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text() if path.exists() else ""
    new_entries = "\n".join(f"## {lesson.title}\n\n{lesson.body}\n" for lesson in lessons)
    path.write_text(existing + new_entries + "\n")


def append_failed_directions(repo_path: Path, directions: list[FailedDirection]) -> None:
    if not directions:
        return
    path = repo_path / FAILED_DIRECTIONS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text() if path.exists() else ""
    new_entries = "\n".join(f"## {d.title}\n\n{d.body}\n\nReason: {d.reason}\n" for d in directions)
    path.write_text(existing + new_entries + "\n")


def write_memory_update(repo_path: Path, update: MemoryUpdate) -> None:
    append_lessons(repo_path, update.lessons)
    append_failed_directions(repo_path, update.failed_directions)
