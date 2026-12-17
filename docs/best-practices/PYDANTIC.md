# PYDANTIC.md — Pydantic v2 as Interface Contracts

_General reference material, not canonical for `clo`. It approves nothing for this project. `docs/CODE_STANDARDS.md` and `docs/TEST_STANDARDS.md` govern._

Audience: expert coding agent. Scope: Pydantic v2 models as the typed interface at seams.
Models define what crosses a seam — the caller's view of the module. They are the machine-readable portion of the interface.

References: [PATTERNS.md] (depth, seams, types), [INTERFACES.md] (interface design), [FASTAPI.md], [SQLMODEL.md].

---

## Core Mandate

**All code MUST use Pydantic v2 patterns. v1 imports, decorators, or methods are forbidden.**
Models are trusted contracts at seams. Behind the seam, trust them — no defensive re-validation.
No legacy accommodations. Schemas are trusted contracts.

---

## Models as Interfaces

**Principle**: A Pydantic model defines what a caller must know to use the module.

**Rules**

* Models at seams are the interface's type-level contract. Design them for the caller's perspective.
* Models behind a seam (internal to a module) are implementation details — keep them private.
* A model should be as small as the seam requires. If the model is nearly as complex as the module's implementation, the module is shallow — consider deepening.
* Request/response model pairs define the full typed interface of an operation.

---

## Imports

**Rules**

* Import only from `pydantic` root.
* Allowed imports: `BaseModel`, `Field`, `ConfigDict`, `field_validator`, `model_validator`.
* No deprecated submodules.

---

## Allowed vs Forbidden (v2 Enforcement)

| Concern                | v2 Pattern                                              | Forbidden v1 Anti-Pattern       |
| ---------------------- | ------------------------------------------------------- | ------------------------------- |
| Config                 | `model_config = ConfigDict(...)`                        | `class Config:`                 |
| Field validation       | `@field_validator("field")`                             | `@validator("field")`           |
| Cross-field validation | `@model_validator(mode="after")`                        | `@root_validator`               |
| Export                 | `.model_dump()`, `.model_dump_json()`                   | `.dict()`, `.json()`            |
| Parsing                | `Model.model_validate(obj)` / `.model_validate_json()`  | `.parse_obj()`, `.parse_raw()`  |
| Defaults               | `Field(default_factory=...)`                            | mutable defaults                |

---

## Field Design

**Principle**: Constrain at the interface; trust behind it.

**Rules**

* Use declarative constraints (`min_length`, `ge`, `pattern`, `Literal`, enums) — these are interface documentation.
* Narrow types aggressively. Callers should find it impossible to construct an invalid instance.
* `Optional[T]` only when `None` is an intentional part of the interface contract.
* No sentinel values. If a field can be absent, use `Optional` or exclude it from the model.

---

## Validation as Interface Enforcement

**Principle**: Validators enforce the interface invariants — nothing more.

**Rules**

* `@field_validator` for normalization and coercion at the seam (trim whitespace, lowercase, parse).
* `@model_validator(mode="after")` for cross-field invariants that are part of the interface contract.
* Do not repeat checks already enforced by types/constraints.
* Never re-validate models manually behind the seam — the contract was enforced at entry.
* Business rules belong in the module's implementation, not in model validators.
* Raise `ValueError` for contract violations; framework seams translate these to appropriate responses (HTTP 422).

---

## Serialization

**Rules**

* `.model_dump()` for Python-native output at internal seams.
* `.model_dump_json(indent=2)` for readable JSON; omit `indent` only when storage-sensitive.
* `exclude_none=True` only when omission is part of the interface semantics.
* For partial updates, define explicit `Patch` models — do not weaken the primary interface model.

---

## Composition and Depth

**Principle**: Model complexity reflects interface complexity. Keep both small.

**Rules**

* One file per model family (request + response + supporting types) if cohesive.
* Avoid deep inheritance hierarchies — they spread the interface across multiple files, reducing locality.
* Composition over inheritance. Embed models rather than extending them.
* Cross-model validation is forbidden inside models. If two models interact, that logic belongs in the module's implementation behind the seam.

---

## Immutability

**Rules**

* Use `ConfigDict(frozen=True)` for models that represent values crossing a seam (they should not be mutated by the receiver).
* Never mutate models in place. Use `.model_copy(update={...})` to produce new instances.

---

## Datetime & Dynamic Defaults

**Rules**

* Always `datetime.now(timezone.utc)` — never `datetime.utcnow()`.
* Store timezone-aware datetimes only.
* Use `default_factory` for dynamic defaults (timestamps, UUIDs). These are evaluated once at the seam.

---

## Any Typing

**Principle**: Contracts must be explicit.

**Rules**

* Never use `Any`.
* If absolutely unavoidable, annotate with `Any` and add `# TODO refine type`.
* For intentionally open-ended data at interface boundaries (adapter-specific payloads, extensible metadata), use `dict[str, object]` with a `Field(description=...)` justifying the escape hatch.

---

## Anti-Patterns

* v1 APIs (`@validator`, `@root_validator`, `.dict()`, `.json()`, `.parse_obj()`, `.parse_raw()`).
* Defaults using `datetime.utcnow()`.
* Defensive re-validation behind the seam.
* Business logic in validators (DB lookups, external calls).
* Bare `except Exception` in validators.
* Models that are as complex as the module behind them (shallow depth).
* `Any` in model fields — violates typed interface contract.
* Silent fallbacks or coercions that hide caller errors.

---

## Quick Checklist

* [ ] Pydantic v2 only; no legacy APIs.
* [ ] Config via `ConfigDict`; no `class Config`.
* [ ] Models designed from the caller's perspective (interface, not implementation).
* [ ] Declarative constraints enforce the contract at the seam.
* [ ] Validators normalize and enforce invariants only.
* [ ] No defensive re-checks behind the seam.
* [ ] Datetime defaults via `default_factory=datetime.now(timezone.utc)`.
* [ ] `.model_dump()` / `.model_dump_json(indent=2)` only.
* [ ] Imports only from `pydantic` root.
* [ ] Model complexity proportional to interface complexity (depth).
* [ ] Frozen models for values crossing seams.
* [ ] Cohesive model grouping only.
* [ ] No `Any`; no business logic in models.
* [ ] Cross-model validation forbidden inside schemas.
