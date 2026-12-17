# ADR-0011: Framework provides primitives, not memory/transform/trust policy

## Status

Accepted. The decision holds: the framework ships no memory, transform or trust-policy abstraction for a single consumer. The primitive inventory is retired (`classified_run`, `RoleRunner`, `post_process`, `context_provider`, skills, `prior_terminal` as planner memory; ADR-0013). Adapters now compose the published contract in `docs/architecture.md` (Adapters) and make any model call of their own through their own client. The trust-topology concern now sits behind the endpoint and release seams, which a later hosted feature can change without changing their callers. Read the body as the historical reasoning for declining each abstraction.

## Context

An external consumer adapter raised three capabilities it needs from the
framework:

1. **LLM-mediated memory synthesis** — cross-iteration consolidation with
   supersession metadata, `no_durable_lesson` judgment, and compression.

2. **Output transform** — an LLM call at a trust boundary that re-expresses
   runner output before evaluation (the adapter's "downstream transform").

3. **Trust topology enforcement** — per-role endpoint routing and data-class
   classification so that confidential content never reaches an untrusted
   model endpoint.

Each of these is a real requirement for at least one adapter. The question
is whether the framework should ship dedicated abstractions for them.

## Decision

The framework does **not** ship `drive_transform`, a cross-iteration-state
Role slot or lifecycle hook, or data-class enforcement on `classified_run`.
Instead, it documents the existing primitives that adapters compose to build
these capabilities.

### Why not `drive_transform`

The Output transform is an LLM call with retry + structured output — exactly
`classified_run`'s contract. The adapter calls `classified_run` directly from
inside `post_process` (already an adapter hook on the workflow path). The
30–50 lines of "duplicated" retry that a `drive_transform` helper would save
are one function call to `classified_run`. Building a framework abstraction
for one consumer's pattern is speculative generalization.

If multiple adapters develop Output transform needs, extract a helper then.

### Why not a cross-iteration-state Role slot or `write_memory` hook

ADR-0008 establishes that planner research context arrives through
tools/skills and the inline `prior_terminal` rendering — the framework
holds no durable side-channel of its own. Neither a dedicated Role slot,
a workflow node, nor an adapter Protocol hook (`write_memory`) is
warranted for adapters that *do* want durable cross-iteration state:

- Such state is consumed by exactly one role (the planner). The agent
  abstraction says it belongs to the agent that uses it.
- It's not a routing decision (doesn't branch the workflow).
- It has no upstream correction signal (no Check, no Feedback from downstream).
- Its failure mode is "write worse state" — not "halt the chain" or
  "abandon the iteration."
- A `write_memory` hook formalizes a lifecycle position ("post-terminal")
  that the framework doesn't need to own.

Adapters that want durable state do it inside the planner's `RoleRunner`
override (ADR-0006), using `classified_run` or their own runner for any
LLM-mediated synthesis. The framework threads the prior terminal via
`IterationInput.prior_terminal` — that's the only framework-side support
needed.

### Why not data-class enforcement

Data-class enforcement (preventing confidential content from reaching
untrusted endpoints) is adapter-specific policy. The right enforcement
point is inside the adapter's custom `RoleRunner`, before the LLM call —
not in `classified_run` (which is framework infrastructure unaware of
adapter trust boundaries).

The `role_runner(role)` override (ADR-0006) already lets adapters return
different runners per role, each pointing at different endpoints. An adapter
with trust requirements implements classification inside its runner. The
framework doesn't need to know about trust topology.

### Primitive inventory

Adapters compose these existing seams:

| Primitive | Purpose | Available to |
|-----------|---------|-------------|
| `classified_run` | Retry + error classification for any LLM call | Any code with an agent reference |
| `RoleRunner` (ADR-0006) | Schema retry + skills + structured output | Adapter via `role_runner(role)` override |
| `prior_terminal` on `IterationInput` | Prior iteration terminal for planner memory work | Planner RoleRunner / pre-step |
| `post_process` | Post-LLM-call transformation hook | Adapter hook on each Role |
| `context_provider` | Per-role context injection | Adapter hook on each Role |
| Skill set (`SkillsProvider`) | Structured tool access | Adapter via skills builder |

### When to revisit

If a **second** adapter needs the same pattern (Output transform, memory
synthesis, trust routing) and finds itself duplicating >100 lines of
non-trivial logic that `classified_run` alone doesn't cover, that's the
signal to extract a shared helper. One consumer is not enough.

## Consequences

- The framework stays lean — no speculative abstractions for single-consumer
  patterns.
- Adapters have full freedom to compose primitives in ways the framework
  didn't anticipate. The seam surface is wide (six primitives) but shallow
  (each does one thing).
- The cost is documentation: adapters need to know which primitive to reach
  for. This ADR and AGENTS.md serve as the guide.
- If the second consumer arrives and the pattern is genuinely shared, the
  extraction is mechanical — the primitives are already factored. The cost
  of waiting is near-zero.
