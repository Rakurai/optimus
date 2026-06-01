"""Shared `build_skill()` helper for the skill modules.

Per ADR-0004, each skill is constructed per-iteration with closed-over
context. Every skill module previously declared two artifacts: a module-level
`Skill` with stub script registrations, and a `build_<skill>(ctx) -> Skill`
factory that built a fresh `Skill` capturing context. This helper
collapses that duplication — modules now declare only the factory.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from agent_framework import Skill

from clo.role_runner import SkillSpec

ScriptEntry = tuple[str, str, Callable[..., str]]


def build_skill(
    *,
    name: str,
    description: str,
    content: str,
    scripts: Sequence[ScriptEntry],
) -> Skill:
    """Build a `Skill` with the given scripts registered.

    Args:
        name: Skill name (kebab-case).
        description: One-line skill description.
        content: Markdown body describing the skill's scripts.
        scripts: Each entry is `(script_name, script_description, callable)`.
            The callable is registered as-is — wrap it in a closure to
            inject per-iteration context before passing it in.
    """
    skill = Skill(name=name, description=description, content=content)
    for script_name, script_description, fn in scripts:
        skill.script(name=script_name, description=script_description)(fn)
    return skill


def build_skill_specs(
    *,
    name: str,
    scripts: Sequence[ScriptEntry],
) -> list[SkillSpec]:
    """Emit one :class:`SkillSpec` per script (ADR-0006 spec granularity).

    Spec names are namespaced as ``"<skill>.<script>"`` so the default
    runner can reconstitute a multi-script ``agent_framework.Skill``
    by partitioning on the first ``"."``.
    """
    return [
        SkillSpec(name=f"{name}.{script_name}", description=desc, invoke=fn)
        for script_name, desc, fn in scripts
    ]
