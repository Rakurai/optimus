# INTERFACES.md — Interface Design at Seams

_General reference material, not canonical for `clo`. It approves nothing for this project. `docs/CODE_STANDARDS.md` and `docs/TEST_STANDARDS.md` govern._

Applies to all modules exposing interfaces to callers.
Voice: imperative, rule-based. Audience: expert coding agent.
Scope: how to design interfaces that maximize depth (leverage for callers, locality for maintainers).

---

## Core Principles

* The **interface** is everything a caller must know: types, invariants, error modes, ordering constraints, configuration, performance characteristics. Not just the type signature.
* A deep interface hides complexity — callers get leverage without learning the implementation.
* APIs are **predictable, self-documenting, and consistent**.
* The interface is the test surface. If tests need to reach past it, the module is the wrong shape.
* Design it twice: your first interface is unlikely to be the best.

---

## Depth at the Interface

**Principle**: Maximize behaviour per unit of interface.

**Rules**

* A good interface is smaller than the implementation it hides. Count concepts the caller must learn, not lines.
* Each entry point should do one complete thing — not one step of a multi-step ceremony the caller must choreograph.
* If callers must call methods in a specific order, that ordering constraint is part of the interface. Reduce it by internalizing the sequence.
* If callers must combine multiple calls to achieve a common outcome, the interface is too granular. Provide a single deep entry point for the common case.
* Fewer parameters is better — use progressive disclosure (required args, then optional config, then extension points).

---

## Seam Placement

**Principle**: Choose where the seam lives deliberately — it determines what varies and what's stable.

**Rules**

* Place seams where behaviour genuinely varies (production vs test, one strategy vs another).
* One adapter = hypothetical seam. Two adapters = real seam. Do not pre-place seams for variation that doesn't exist yet.
* Internal seams (private to a module's implementation) are fine for testability. Don't expose them through the external interface.
* When two modules always change together and test together, they likely belong behind one interface. Merge them.

---

## Interface Stability

**Principle**: Interfaces are expensive to change. Implementations are cheap.

**Rules**

* Design interfaces to survive implementation rewrites. What's behind the seam can change freely; what crosses it should be stable.
* Return typed models at seams, not implementation details (raw ORM objects, framework internals, unstructured dicts).
* Use explicit error types at seams — callers depend on the error contract.
* Avoid leaking ordering constraints or internal state through the interface.

---

## Response Envelope (HTTP Seams)

**Principle**: All HTTP JSON responses (except raw binary streaming) must use `APIResponse<T>`.

**Canonical Contract**

```python
class APIError(BaseModel):
    code: str
    message: str

class APIResponse(BaseModel, Generic[T]):
    success: bool
    data: Optional[T] = None
    error: Optional[APIError] = None
```

Typescript mirror:

```ts
interface APIError { code: string; message: string }
interface APIResponse<T> { success: boolean; data: T | null; error: APIError | null }
```

**Rules**

* Success: `success: true`, `data` populated, `error` null.
* Failure: `success: false`, `error` populated, `data` null.
* `error.code`: machine-readable UPPER_SNAKE_CASE (e.g., `UNAUTHORIZED`, `INTERNAL_ERROR`).
* `error.message`: safe human-readable text for UI display.
* No other envelope fields without updating this contract.
* Allowed exceptions: raw binary streaming endpoints (documented).

---

## Response Contract (CLI Seams)

**Principle**: CLI tools use exit codes for success/failure signaling and typed JSON on stdout for structured output.

**Rules**

* Exit 0 = success. Structured result object printed as JSON to stdout.
* Exit non-zero = failure. Structured error object printed as JSON to stderr.
* The result object is the bare typed model (no wrapper envelope) — the exit code carries the success/failure signal that `APIResponse.success` carries in HTTP.
* CLI error output follows:

```python
class CLIError(BaseModel):
    code: str          # machine-readable UPPER_SNAKE_CASE
    message: str       # human-readable description
    details: dict[str, object] | None = None
```

* Streaming progress (e.g., long-running commands) uses JSON lines on stderr; final result on stdout.
* MCP tools that wrap CLI subcommands inherit the CLI contract — they return the parsed stdout JSON directly via MCP protocol.

---

## Response Contracts (General)

**Principle**: Uniform, predictable shapes at every seam.

**Rules**

* Define a canonical response shape for each seam type (HTTP, CLI, inter-module).
* Success and failure paths must be structurally distinct and typed — no ambiguous shapes.
* Machine-readable error codes for programmatic callers; human-readable messages for display.
* Do not construct error shapes manually at each call site — centralize translation.

---

## Exception Translation at the HTTP Seam

**Principle**: Domain exceptions are translated into canonical HTTP responses at a single point.

**Rules**

* Domain modules raise domain-specific exceptions (not `HTTPException`). They do not know about HTTP status codes.
* A central exception handler catches domain exceptions and maps them to `APIResponse(success=false, error={...})` with appropriate status codes.
* Domain-specific error codes are mapped centrally by inspecting exception type.
* Do not construct error envelopes manually in endpoints.

---

## Error Contracts

**Principle**: Errors are part of the interface. Define them explicitly.

**Rules**

* Each module declares which errors can cross its seam. Undeclared errors should propagate or crash.
* Translate exceptions at seam boundaries into the module's declared error vocabulary.
* Do not mask errors. If something fails, the caller must know through the interface.
* Central handlers at framework seams (HTTP, CLI) map internal errors to the response contract.

---

## Authentication

**Principle**: Token-based identity verification as an adapter at the request seam.

**Rules**

* Use `Authorization: Bearer <access_token>`.
* Access tokens are short-lived; refresh via endpoint.
* Support refresh tokens for continuity.
* Provide logout/token revocation.
* Only registration/login endpoints are unauthenticated.
* Auth is injected as a dependency (adapter) — not scattered through business logic.
* The auth seam produces a verified identity; modules behind it trust that identity.
* No re-verification behind the auth seam.

---

## Long-Running Operations

**Principle**: Async work uses job tracking.

**Rules**

* Long tasks return `{job_id}` in `data`.
* Provide `/jobs/{id}/status` for polling.
* Status must include: `status`, `updated_at`, and optionally `progress`, `result`, `error`.
* Never block request/response cycles.

---

## Consistency & Predictability

**Principle**: Uniform patterns reduce interface surface area across a codebase.

**Rules**

* RESTful verbs only: GET, POST, PUT, PATCH, DELETE.
* Resource-based URLs; no RPC-style verbs.
* Schema-first payloads only; no ad-hoc JSON.
* All modules of the same kind should present the same interface shape to callers.
* Predictability reduces the effective interface — callers learn the pattern once.
* Explicit fields preferred (e.g., `is_active: bool` instead of overloading null).
* **Pagination is forbidden in PoC**: all endpoints must return full results for their scope.

---

## Design It Twice

When exploring a module's interface, generate at least two radically different designs before committing:

1. **Minimize the interface** — aim for 1–3 entry points. Maximise leverage per entry point.
2. **Maximise flexibility** — support many use cases and extension.
3. **Optimise for the common caller** — make the default case trivial.

Compare by depth (leverage at the interface), locality (where change concentrates), and seam placement. Pick or combine.

---

## Quick Checklist

* [ ] Interface is smaller than the implementation (measured in concepts, not lines).
* [ ] Callers achieve outcomes in one call, not multi-step ceremonies.
* [ ] HTTP responses use canonical `APIResponse<T>`. CLI responses use exit codes + bare typed JSON.
* [ ] Errors always populate `error`, never embedded in `data`.
* [ ] Domain exceptions raised in code; central handler maps to canonical HTTP error.
* [ ] Auth via Bearer tokens; refresh and revoke supported.
* [ ] Long jobs tracked via `{job_id}` + status endpoint.
* [ ] Seam placed where behaviour actually varies (not hypothetically).
* [ ] RESTful resource design enforced.
* [ ] No pagination, retries, or fallbacks allowed.
* [ ] Considered at least two interface designs before committing.
* [ ] Tests exercise the interface only — survive internal refactors.

---

## Deferred / Out of Scope

* No versioning in PoC.
* No WebSockets/SSE until RFC is accepted.
* No cursor/page-based pagination — explicitly forbidden.
* No speculative retry semantics at client or server layer.
