from __future__ import annotations

from pathlib import Path

from agent_framework import Skill

from clo.core.git_ops import get_diff_stat
from clo.core.proposer_precheck import check_surface_compliance, check_syntax
from clo.models.manifest import Manifest
from clo.role_runner import SkillSpec
from clo.skills._helper import ScriptEntry, build_skill, build_skill_specs

_DESCRIPTION = (
    "Validate proposed file changes for syntax correctness and surface compliance. "
    "Use after writing files to check if they will pass validation."
)
_CONTENT = """\
Validate files in the worktree before submitting for evaluation.

## Scripts

- `validate_syntax` — Check a file for syntax errors (JSON, YAML, Python)
- `validate_surface_compliance` — Check that all changed files are within the optimization surface
- `diff_summary` — Show which files have been modified in the worktree
"""


def validate_syntax(worktree_path: str, file_path: str) -> str:
    target = Path(worktree_path) / file_path
    if not target.exists():
        return f"Error: {file_path} does not exist."

    errors = check_syntax(target)
    if not errors:
        return f"{file_path}: syntax OK"
    return "\n".join(f"- {e.message}" for e in errors)


def validate_surface_compliance_script(
    worktree_path: str, manifest_json: str, baseline_ref: str
) -> str:
    import json

    manifest = Manifest.model_validate(json.loads(manifest_json))
    cwd = Path(worktree_path)

    try:
        changed_files = get_diff_stat(cwd=cwd, baseline=baseline_ref)
    except Exception as e:
        return f"Error getting diff: {e}"

    if not changed_files:
        return "No files changed."

    errors = check_surface_compliance(changed_files, manifest.surface)
    if not errors:
        return f"All {len(changed_files)} changed files are within the surface."
    return "\n".join(f"- {e.path}: {e.message}" for e in errors)


def diff_summary(worktree_path: str, baseline_ref: str) -> str:
    cwd = Path(worktree_path)
    try:
        changed = get_diff_stat(cwd=cwd, baseline=baseline_ref)
    except Exception as e:
        return f"Error: {e}"

    if not changed:
        return "No files changed."
    return "\n".join(f"- {f}" for f in changed)


def _validator_scripts(
    worktree_path: Path, manifest: Manifest, baseline_ref: str
) -> list[ScriptEntry]:
    manifest_json = manifest.model_dump_json()

    def _syntax(file_path: str) -> str:
        return validate_syntax(str(worktree_path), file_path)

    def _compliance() -> str:
        return validate_surface_compliance_script(str(worktree_path), manifest_json, baseline_ref)

    def _diff() -> str:
        return diff_summary(str(worktree_path), baseline_ref)

    return [
        ("validate_syntax", "Check syntax", _syntax),
        ("validate_surface_compliance", "Check surface compliance", _compliance),
        ("diff_summary", "Show changed files", _diff),
    ]


def build_patch_validator(*, worktree_path: Path, manifest: Manifest, baseline_ref: str) -> Skill:
    return build_skill(
        name="patch-validator",
        description=_DESCRIPTION,
        content=_CONTENT,
        scripts=_validator_scripts(worktree_path, manifest, baseline_ref),
    )


def build_patch_validator_specs(
    *, worktree_path: Path, manifest: Manifest, baseline_ref: str
) -> list[SkillSpec]:
    return build_skill_specs(
        name="patch-validator",
        scripts=_validator_scripts(worktree_path, manifest, baseline_ref),
    )
