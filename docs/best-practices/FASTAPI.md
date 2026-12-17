# FASTAPI.md — HTTP Layer as a Seam

_General reference material, not canonical for `clo`. It approves nothing for this project, and `clo` exposes no HTTP API. `docs/CODE_STANDARDS.md` and `docs/TEST_STANDARDS.md` govern._

Rules for FastAPI as the HTTP seam between external callers and deep domain modules.
Voice: imperative, rule-based. Audience: expert coding agent.

**Scope**: Applies to projects that expose HTTP APIs via FastAPI. Does not apply to CLI tools or MCP servers that use non-HTTP protocols. For CLI output contracts, see INTERFACES.md § "Response Contract (CLI Seams)".

References: [PATTERNS.md] (depth, seams, fail-fast), [INTERFACES.md] (contracts), [PYDANTIC.md] (models at seams), [SQLMODEL.md] (persistence).

---

## Core Principles

* Prioritize clarity and handoff readiness over optimizations.
* FastAPI routes are the **outermost seam** — they translate HTTP into the module's interface and back.
* Routes are thin: parse, validate, delegate to a deep module, translate the result. No business logic in routes.
* The HTTP layer is an **adapter** for the domain module. The domain module doesn't know it's behind HTTP.
* Depth lives in the domain module, not the route handler.
* Never introduce defensive or fallback logic.

---

## Routes as Thin Adapters

**Principle**: A route handler is an adapter at the HTTP seam. It adds no depth — it translates.

**Rules**

* Route handlers: validate input (via Pydantic), call domain module, translate response. Three steps max.
* Business logic in routes fails the deletion test — if you deleted the route, where would the logic go? Into callers (N frontends, tests, CLI). That means it belongs in the module.
* If a route grows beyond translation, extract the logic into the domain module. The route should become shallower, not deeper.

---

## URL Design & Routing

**Principle**: Resource-based REST endpoints with validated parameters.

**Rules**

* Use resource-oriented paths: `/collections/{id}/media/{id}`.
* Represent actions as subresources: `/jobs/{job_id}/status`.
* Avoid RPC-style verbs: `/process-video`.
* Validate IDs via dependencies, not inline checks.

---

## Request & Response Models

**Principle**: Models at the HTTP seam define the external interface.

**Rules**

* Always define request/response models (Pydantic v2). These are the interface contract.
* Never return internal types through the seam (ORM objects, domain internals).
* Response models shape what the caller sees — design from the caller's perspective.
* Use `Field` constraints for validation at the seam; trust behind it.
* Define explicit service-specific models; avoid generic bases.

---

## Dependency Injection

**Principle**: Dependencies are adapters injected at the route seam.

**Rules**

* Use `Depends` to inject adapters (database sessions, auth, external clients).
* Dependencies handle retrieval and validation of resources — routes don't.
* Dependencies are the seam where you swap production adapters for test adapters.
* Do not create dependencies inside route handlers or domain modules.

---

## Error Handling at the HTTP Seam

**Principle**: The HTTP layer translates domain errors into HTTP responses.

**Rules**

* Domain modules raise domain exceptions. They do not know about HTTP status codes.
* A central exception handler at the HTTP seam translates domain exceptions into the canonical `APIResponse` (see INTERFACES.md).
* Map errors to correct status codes (400, 401, 403, 404, 409, 422, 500, 502).
* Routes may catch specific errors only to add HTTP-specific context before re-raising.
* Wrap external exceptions only to add meaningful context; otherwise propagate.
* Do not mask errors. Uncaught exceptions crash the process — this is informative during development.
* No retry, no fallback, no silent swallowing.

---

## Type Safety

**Principle**: Explicit contracts in every function.

**Rules**

* Use direct imports for types.
* `TYPE_CHECKING` is allowed only for unavoidable circular imports, with inline justification.
* All public methods must have complete type annotations.

---

## Domain Module Design

**Principle**: Deep modules behind the HTTP seam.

**Rules**

* Domain modules contain the real logic — they provide leverage to callers (routes, tests, CLI, workers).
* Domain modules are testable directly through their interface — without HTTP. The route is just one adapter.
* Separate concerns: domain logic, persistence (repository adapter), and external integrations (port adapters).
* One deep domain module is better than many shallow "service" classes that just delegate.
* Domain services contain only domain logic. Shared services contain only cross-cutting utilities. No domain knowledge in shared services.

---

## Persistence as Internal Seam

**Principle**: The database is a local-substitutable dependency behind an internal seam.

**Rules**

* Repositories encapsulate persistence. Domain modules depend on a repository interface (port).
* Services own transaction boundaries.
* Session handling belongs to a dependency/db_manager.
* Test with a real DB (or local substitute like SQLite/PGLite) — not by mocking the repository. The repository is an internal seam, not the module's external interface.

---

## Worker Communication

**Principle**: Workers interact via explicit job endpoints.

**Rules**

* Workers call `/jobs/{id}/status`.
* Job lifecycle is tracked via JobService and domain callbacks.
* For work >250ms, use explicit job queue + status endpoint.
* `BackgroundTasks` allowed only for trivial fire-and-forget effects (e.g., audit log).

---

## Logging

**Principle**: Minimal, contextual logs at the seam.

**Rules**

* Apply universal logging principles from [PATTERNS.md].
* Log errors before raising.
* Do not duplicate logs; log once at the boundary.

---

## Configuration

**Principle**: Configuration is validated at startup, at the outermost seam.

**Rules**

* Use Pydantic `BaseSettings` v2. Environment-driven.
* Provide sane defaults; override via env.
* Validate at startup. Crash if invalid — fail-fast at the seam.
* Prefer connection URL env vars (`POSTGRES_URL`).
* No magic constants in code. Configuration crosses the seam once, at startup.

---

## Testing

**Principle**: Test domain modules through their interface. Test routes as integration.

**Rules**

* Domain modules get their own tests — exercised through their interface, not HTTP.
* Route tests are integration tests: verify HTTP request → domain module → HTTP response. They prove the adapter works.
* Write **happy-path contract tests** (request → response). Do not author failure/edge-case tests in PoC.
* Mock only true-external adapters in tests. Use real DB (or local substitute) for persistence tests.
* If you're testing business logic through HTTP, the logic is in the wrong place.

---

## Documentation & Handoff

**Principle**: Self-documenting APIs.

**Rules**

* Rich field descriptions in schemas.
* Endpoint docstrings for OpenAPI generation.
* Example requests/responses included where useful.
* Provide a health check endpoint.
* Ensure Docker-ready service layout and configuration.

---

## Quick Checklist

* [ ] Routes are thin adapters: validate, delegate, translate. No business logic.
* [ ] Resource-based URLs only.
* [ ] Domain modules are deep — testable without HTTP.
* [ ] Pydantic v2 models define the external interface at the HTTP seam.
* [ ] Dependencies injected via `Depends` — swappable adapters.
* [ ] Central error handler translates domain exceptions to HTTP responses.
* [ ] Explicit type annotations on all public functions.
* [ ] Job queue for long tasks; no misuse of BackgroundTasks.
* [ ] Configuration validated at startup; crash on invalid.
* [ ] Logging minimal/contextual (see PATTERNS.md).
* [ ] Domain tests exercise the module interface; route tests prove the HTTP adapter.
* [ ] Docker-friendly, handoff-ready structure.
