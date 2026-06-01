# ADR-0011: Framework provides primitives, not memory/transform/trust policy

## Status

Accepted

## Context

The comfy-opt adapter (imminent external consumer) raised three capabilities
it needs from the framework:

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

The framework does **not** ship `drive_transform`, a memory-summarizer Role
slot, or data-class enforcement on `classified_run`. Instead, it documents
the existing primitives that adapters compose to build these capabilities.

### Why not `drive_transform`

The Output transform is an LLM call with retry + structured output — exactly
`classified_run`'s contract. The adapter calls `classified_run` directly from
inside `post_process` (already an adapter hook on the workflow path). The
30–50 lines of "duplicated" retry that a `drive_transform` helper would save
are one function call to `classified_run`. Building a framework abstraction
for one consumer's pattern is speculative generalization.

If multiple adapters develop Output transform needs, extract a helper then.

### Why not a memory-summarizer Role slot

ADR-0008 established that memory format is adapter-owned via `write_memory`.
An adapter that wants LLM-mediated memory synthesis calls `classified_run`
or its own `RoleRunner` inside `write_memory`. The framework doesn't need a
dedicated Role slot or workflow node for this:

- It's not a routing decision (doesn't branch the workflow).
- It has no upstream correction signal (no Check, no Feedback from downstream).
- Its failure mode is "write a worse memory file" — not "halt the chain" or
  "abandon the iteration."

A framework-mandated post-commit Role slot would force all adapters through
a seam most don't need, or make it optional — in which case it's just a hook,
which `write_memory` already is.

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
| `write_memory` (ADR-0008) | Adapter-owned memory projection | Adapter override |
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
