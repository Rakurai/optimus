"""Declarative description of an LLM-mediated workflow Role.

A :class:`RoleSpec` captures everything the framework needs to drive a Role
through one bounded retry-with-Feedback loop: which underlying agent role
to resolve, how to build its skill set and dynamic prompt, what response
shape to parse, what to call the failure mode in the abandon envelope, and
how to react when schema retry or Check retry burns out.

Specs are constructed once at module import in :mod:`clo.workflow.role_specs`
and consumed by :func:`clo.core.role_spec.drive_role`. They are pydantic
models so the cross-field invariants (``checks`` ↔ ``check_burnout_envelope``,
``schema_burnout=='fallback'`` ↔ ``fallback_factory``) fail fast at
construction time rather than mid-iteration.

Callable fields are typed ``Callable[..., Any]``. The framework owns the
actual signatures (``drive_role`` is the single caller), so the spec stays
in ``models/`` without dragging higher-layer types — ``IterationContext``,
``SkillSpec``, the discriminated workflow message union — across the
``models → core/workflow`` boundary.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal, Self

from pydantic import BaseModel, model_validator

from clo.models.abandon_envelope import RoleMalformedReason

SchemaBurnoutPolicy = Literal["halt", "abandon", "fallback"]


class RoleSpec(BaseModel):
    """Single declarative description of an LLM-mediated workflow Role.

    See module docstring for the contract. Cross-field invariants enforced
    at construction time:

    * ``checks`` set ↔ ``check_burnout_envelope`` set — a Role with Check
      stages must declare how Check burnout maps to an abandon envelope.
    * ``schema_burnout == "fallback"`` ↔ ``fallback_factory`` set — the
      fallback policy is meaningless without a deterministic value to
      substitute.
    """

    role: str
    instructions_builder: Callable[..., str]
    skills_builder: Callable[..., Any]
    prompt_builder: Callable[..., Any]
    output_builder: Callable[..., Any]
    response_format: type[BaseModel]
    trigger: str
    malformed_reason: RoleMalformedReason
    schema_burnout: SchemaBurnoutPolicy
    checks: tuple[Callable[..., Any], ...] = ()
    check_burnout_envelope: Callable[..., Any] | None = None
    fallback_factory: Callable[..., Any] | None = None
    feedback_formatter: Callable[[str], str] | None = None

    model_config = {"arbitrary_types_allowed": True, "frozen": True}

    @model_validator(mode="after")
    def _validate_invariants(self) -> Self:
        has_checks = bool(self.checks)
        has_check_envelope = self.check_burnout_envelope is not None
        if has_checks != has_check_envelope:
            raise ValueError(
                "RoleSpec: `checks` and `check_burnout_envelope` must be set together "
                f"(checks={has_checks}, check_burnout_envelope={has_check_envelope})"
            )

        wants_fallback = self.schema_burnout == "fallback"
        has_fallback = self.fallback_factory is not None
        if wants_fallback != has_fallback:
            raise ValueError(
                "RoleSpec: `fallback_factory` must be set iff "
                f"`schema_burnout == 'fallback'` (schema_burnout={self.schema_burnout!r}, "
                f"fallback_factory={'set' if has_fallback else 'unset'})"
            )

        return self


__all__ = ["RoleSpec", "SchemaBurnoutPolicy"]
