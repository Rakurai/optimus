"""Diff-reader skill — exposes ``git diff <baseline>..HEAD`` to the validator.

Per ADR-0007, the adversarial validator reasons about *what changed* from the
canonical representation (the diff), not from any agent-emitted artifact.
"""

from __future__ import annotations

from pathlib import Path

from agent_framework import Skill

from clo.core.git_ops import get_diff_stat, get_diff_text

diff_reader = Skill(
    name="diff-reader",
    description=(
        "Read the git diff of the iteration worktree against its baseline. "
        "Use to inspect exactly what the proposer changed, in canonical form."
    ),
    content="""\
Read the iteration's diff against the baseline commit.

## Scripts

- `read_diff` — Return the full unified diff (`git diff <baseline>..HEAD`-equivalent),
  including uncommitted edits in the worktree.
- `list_changed_files` — Return only the names of files that differ from the baseline.
""",
)


def read_diff(worktree_path: str, baseline_ref: str) -> str:
    cwd = Path(worktree_path)
    try:
        diff = get_diff_text(cwd=cwd, baseline=baseline_ref)
    except Exception as e:
        return f"Error getting diff: {e}"
    if not diff:
        return "No changes against baseline."
    return diff


def list_changed_files(worktree_path: str, baseline_ref: str) -> str:
    cwd = Path(worktree_path)
    try:
        files = get_diff_stat(cwd=cwd, baseline=baseline_ref)
    except Exception as e:
        return f"Error getting diff: {e}"
    if not files:
        return "No files changed."
    return "\n".join(f"- {f}" for f in files)


diff_reader.script(name="read_diff", description="Read the unified diff")(read_diff)
diff_reader.script(name="list_changed_files", description="List changed files")(list_changed_files)


def build_diff_reader(*, worktree_path: Path, baseline_ref: str) -> Skill:
    skill = Skill(
        name="diff-reader",
        description=diff_reader.description,
        content=diff_reader.content,
    )

    @skill.script(name="read_diff", description="Read the unified diff")
    def _read() -> str:
        return read_diff(str(worktree_path), baseline_ref)

    @skill.script(name="list_changed_files", description="List changed files")
    def _list() -> str:
        return list_changed_files(str(worktree_path), baseline_ref)

    return skill
