from __future__ import annotations

import ast
import json
from pathlib import Path

import yaml

from clo.models.evaluation import ValidationError
from clo.models.manifest import Manifest, SurfaceEntry
from clo.models.policy import Policy


def resolve_effective_surface(manifest: Manifest, policy: Policy) -> list[SurfaceEntry]:
    surface = manifest.surface
    constraints = policy.surface_constraints
    if constraints is None:
        return surface

    if constraints.allowed_ids:
        allowed = set(constraints.allowed_ids)
        surface = [s for s in surface if s.id in allowed]
    elif constraints.allowed_kinds:
        allowed_kinds = set(constraints.allowed_kinds)
        surface = [s for s in surface if s.kind in allowed_kinds]

    return surface


def is_path_in_surface(path: str, surface: list[SurfaceEntry]) -> bool:
    for entry in surface:
        if entry.directory:
            normalized = entry.path.rstrip("/") + "/"
            if path.startswith(normalized) or path == entry.path.rstrip("/"):
                return True
        else:
            if path == entry.path:
                return True
    return False


def check_surface_compliance(
    changed_files: list[str],
    surface: list[SurfaceEntry],
) -> list[ValidationError]:
    errors: list[ValidationError] = []
    for path in changed_files:
        if not is_path_in_surface(path, surface):
            errors.append(
                ValidationError(
                    path=path,
                    message=f"File is outside the declared optimization surface: {path}",
                    category="surface",
                )
            )
    return errors


def check_syntax(file_path: Path) -> list[ValidationError]:
    errors: list[ValidationError] = []
    suffix = file_path.suffix.lower()
    path_str = str(file_path)

    if not file_path.exists():
        return errors

    content = file_path.read_text()

    if suffix == ".json":
        try:
            json.loads(content)
        except json.JSONDecodeError as e:
            errors.append(
                ValidationError(
                    path=path_str,
                    message=f"Invalid JSON: {e}",
                    category="syntax",
                )
            )
    elif suffix in (".yaml", ".yml"):
        try:
            yaml.safe_load(content)
        except yaml.YAMLError as e:
            errors.append(
                ValidationError(
                    path=path_str,
                    message=f"Invalid YAML: {e}",
                    category="syntax",
                )
            )
    elif suffix == ".py":
        try:
            ast.parse(content)
        except SyntaxError as e:
            errors.append(
                ValidationError(
                    path=path_str,
                    message=f"Invalid Python: {e}",
                    category="syntax",
                )
            )

    return errors


def validate_candidate(
    worktree_path: Path,
    manifest: Manifest,
    policy: Policy,
    adapter: object,
    baseline_ref: str,
) -> list[ValidationError]:
    from clo.core.git_ops import get_diff_stat

    effective_surface = resolve_effective_surface(manifest, policy)
    changed_files = get_diff_stat(cwd=worktree_path, baseline=baseline_ref)

    errors: list[ValidationError] = []

    errors.extend(check_surface_compliance(changed_files, effective_surface))

    for rel_path in changed_files:
        full_path = worktree_path / rel_path
        errors.extend(check_syntax(full_path))

    if hasattr(adapter, "validate"):
        adapter_errors = adapter.validate(worktree_path, manifest)
        errors.extend(adapter_errors)

    return errors
