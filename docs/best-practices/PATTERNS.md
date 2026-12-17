# PATTERNS.md — Architectural Foundations

_General reference material, not canonical for `clo`. It approves nothing for this project. `docs/CODE_STANDARDS.md` and `docs/TEST_STANDARDS.md` govern._

Applies to all code (backend, frontend, workers, CLI).
Voice: imperative, rule-based. Audience: expert coding agent.
Scope: universal principles for building deep, testable modules with clear seams.
PoC-ready code that is clean, consistent, and DevOps-handoffable without production hardening.

---

## Vocabulary

Use these terms for architectural discussion. Domain-specific synonyms (Angular "service," FastAPI "route") are fine in their respective docs, but when discussing cross-cutting architecture, prefer this vocabulary.

- **Module** — anything with an interface and an implementation (function, class, package, slice).
- **Interface** — everything a caller must know: types, invariants, error modes, ordering, config.
- **Depth** — leverage at the interface. Deep = much behaviour behind a small interface. Shallow = interface nearly as complex as the implementation.
- **Seam** — where an interface lives; a place behaviour can be altered without editing in place.
- **Adapter** — a concrete thing satisfying an interface at a seam.
- **Leverage** — what callers get from depth.
- **Locality** — what maintainers get from depth: change, bugs, knowledge concentrated in one place.

---

## Core Philosophy

* **Clean break**: treat the codebase as greenfield. No legacy references, no migration bridges, no temporary shims.
* **Depth over decomposition.** Prefer one deep module to many shallow ones. A lot of behaviour behind a small interface gives callers leverage and maintainers locality. Apply the **deletion test** to every module: if deleting it would cause complexity to reappear across N callers, it was earning its keep. If complexity simply vanishes, it was a pass-through.
* **Fail-fast.** Startup validates configuration and dependencies; if invalid, crash immediately with a helpful error. Do not degrade gracefully — surface problems at the seam closest to the cause.
* **Schema-first.** Define strict typed contracts before logic; enforce at seams (the module's interface). Behind the seam, trust validated types.
* **Program to contract.** No defensive programming against inputs already guaranteed by the interface. Trust crosses the seam once; do not re-verify internally.
* **Composition over inheritance**: prefer composition; keep inheritance shallow and local if used.
* **No fallbacks.** The word and practice are forbidden. If something is required, it must be present or the program fails usefully. Fallbacks hide failures and destroy locality.
* **No in-code history**: no versioning, change logs, references to changed/removed code, etc. in the source code. History is the role of the version control system.
* **One adapter = hypothetical seam. Two adapters = real seam.** Do not introduce a seam unless something actually varies across it — or variation is concretely foreseeable (e.g., test substitute, planned migration). Premature abstraction is shallow by definition; but foreseeable variation justifies upfront architecture when refactoring later would be costly.

---

## Depth as Design Goal

**Principle**: Modules earn their existence through leverage and locality.

**Rules**

* Merge small modules that only exist for testability into the module whose interface exercises the real behaviour. The interface is the test surface — if you need to test past it, the module is the wrong shape.
* When multiple modules are tightly coupled (always change together, always tested together), they are likely one module with a confused interface. Consolidate and expose one deep interface.
* Extract a module only when it hides complexity from callers. A helper function that the caller could write in three lines fails the deletion test.
* Internal seams (private to a module's implementation, used by its own tests) are fine. Do not expose them through the external interface.

---

## Type Safety as Interface

**Principle**: Types are the machine-readable portion of the interface.

**Rules**

* Enforce strict typing everywhere (Python: mypy `--strict`; TS: `strict`).
* No `Any` in production paths. Narrow types aggressively (Literal, unions, enums, Protocol). If unavoidable, annotate with `Any` and add `# TODO refine type`.
* For intentionally open-ended data at interface boundaries (e.g., adapter-specific payloads), use `dict[str, object]` with a field description justifying the escape hatch. This is preferred over `Any` because it constrains the key type and signals intent.
* Prefer Protocol/TypedDict over weakening types.
* Public interfaces must be fully typed; `Optional[T]` only when `None` is intentional and part of the interface.
* Types at seams must be explicit. Behind the seam, inference is fine.

---

## Dependency Injection at Seams

**Principle**: Dependencies are adapters injected at seams.

**Rules**

* Declare dependencies in constructors or framework DI. No hidden globals or dynamic imports.
* Classify each dependency:
  - **In-process** — pure computation; no adapter needed.
  - **Local-substitutable** — has a test stand-in (e.g., PGLite); internal seam, not exposed.
  - **Remote but owned** — define a port; inject HTTP adapter for prod, in-memory for tests.
  - **True external** — inject mock adapter for tests.
* Do not create adapters inside business logic. The seam is where you swap them.

---

## Error Handling

**Principle**: Handle only where you own the responsibility; otherwise propagate across the seam.

**Rules**

* Never mask or downgrade errors. No silent catches. No broad `except Exception` without immediate re-raise.
* If an error cannot be meaningfully handled at the current module, let it propagate. The caller's interface contract will handle it. Crashing during PoC is informative.
* Wrap external exceptions into domain errors only when adding context that the caller needs at the seam.

---

## Logging

**Principle**: Log at the module boundary (seam), not inside the implementation. Structured context; signal, not noise.

**Rules**

* Log **start**, **error**, and **completion** of meaningful operations with contextual fields (resource IDs, operation names).
* Do not duplicate logs; one precise log at the seam that owns the operation.
* Never use `print`. Use the project's structured logger.

---

## Interfaces & Resource Design

**Principle**: Predictable, resource-oriented boundaries.

**Rules**

* Use resource-based URLs and appropriate verbs (GET/POST/PUT/PATCH/DELETE) in HTTP services.
* Adhere to the project's interface contract doc (see INTERFACES.md).
* Do not invent ad-hoc JSON shapes; all payloads must be schema-first and typed.

---

## Long-Running Work

**Principle**: Non-blocking orchestration with explicit status (when applicable to the project).

**Rules**

* If work cannot complete within a request boundary, return a **job handle** and expose a status query.
* Do not block threads or event loops waiting for long jobs.
* Keep status schemas typed and minimal (state, updated_at, optional progress/result/error).

---

## Resource & Process Hygiene

**Principle**: Leave the system clean on all paths.

**Rules**

* Validate config and external resources at startup; import required packages at module scope so missing deps fail early.
* Ensure cleanup of files/sockets/subprocesses on success, failure, and cancellation paths.

---

## Testing

**Principle**: The interface is the test surface. Prove the happy path works; avoid test whirlpools.

**Rules**

* Test through the module's interface. Tests and callers cross the same seam.
* Write **happy-path** tests that confirm contracts and core flows execute successfully.
* **PoC stage**: Do not construct failure scenarios or exhaustive edge-case matrices. Prefer a few high-signal integration/contract tests over broad unit coverage.
* **v1 stage**: Test error paths that are explicitly specified in the product requirements (e.g., documented failure categories, resume/recovery behaviour). Still avoid speculative edge-case matrices — test the failure modes the system is designed to handle, not hypothetical ones.
* When deepening modules, old unit tests on merged shallow modules become waste — delete them. Replace with tests at the new interface.
* Tests assert on observable outcomes through the interface, not internal state. They must survive internal refactors.
* Mock only adapters at seams — not internal functions.
* If tests or code fail, fix the **implementation**, not by trivializing tests.

---

## Documentation

**Principle**: Interfaces document themselves through types and naming. Comments explain non-obvious constraints.

**Rules**

* One module per file unless a small cohesive family fits together.
* Names carry intent; comments explain **why** (invariants, workarounds, constraints), not **what**.
* No in-code history (versioning, change logs, references to removed code). That belongs in version control.
* Keep domain specifics (logging impl, framework mechanics) in domain docs; keep universal rules here.

---

## Prohibited Practices

* "Fallback" anything (terminology or behaviour).
* Defensive checks against already-validated inputs behind the seam.
* Silent failure, log-and-continue, or catching without re-raising.
* Legacy/migration/temporary bridging code.
* Premature seams (one adapter, no foreseeable variation).
* Extracting modules that fail the deletion test.
* Testing past the interface (mocking internals, asserting on private state).

---

## Quick Checklist

* [ ] Greenfield mindset: no legacy/migration code.
* [ ] Every module passes the deletion test (complexity concentrates, not vanishes).
* [ ] Interfaces are small relative to the behaviour behind them (depth).
* [ ] Seams exist only where two or more adapters are justified.
* [ ] Strict typing; no `Any` (or TODO-marked if unavoidable).
* [ ] DI explicit; no hidden globals/dynamic imports.
* [ ] Dependencies injected at seams; classified by category.
* [ ] Fail-fast on config/deps; helpful crash messages.
* [ ] Errors propagate to the owning seam; otherwise crash.
* [ ] Structured logs for start/error/complete; no `print`.
* [ ] Resource-based interfaces; schema-first; **no pagination**.
* [ ] Long-running work uses explicit job handles (only if applicable).
* [ ] Happy-path tests always; error-path tests for documented failure categories (v1 only).
* [ ] Tests exercise the interface, not the implementation.
* [ ] Comments/docstrings add non-obvious value only.
* [ ] No fallbacks, no defensive re-checks, no premature abstraction.
