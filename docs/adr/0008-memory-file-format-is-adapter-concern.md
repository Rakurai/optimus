# ADR-0008: Memory is planner-internal state

## Status

Accepted

## Context

In every common framing of "agent with memory," memory is a component the
agent owns — the agent reads it before acting; the agent writes it as
part of acting. Memory is not a separate stage in a pipeline.

The optimus chain's primary stateful actor is the planner: it strategizes
over chain history, decides what to try next, and is the only role that
needs cross-iteration recall. The other roles operate on a single
iteration's context. If memory is the planner's recall surface:

- **Reads** of memory are planner work (only the planner reads
  `clo/memory/*`).
- **Writes** of memory are also planner work — specifically, the planner's
  iteration-start step "ingest what just happened" before producing the
  next plan.

A framework-level memory lifecycle hook (post-terminal `write_memory`,
or a memory-summarizer Role slot) would constrain adapters into the
framework's chosen lifecycle position and force every adapter through a
single memory shape. Adapters that need a different memory structure —
structured supersession metadata, lever-based insights, compression, or
`no_durable_lesson` markers — would have to encode structured data into
unstructured `title`/`body` strings. This is the same encoding
anti-pattern that motivated typed envelopes for commit messages
(ADR-0007).

## Decision

Memory is planner-internal state. The framework has no memory lifecycle
hook, no memory-specific Protocol method, and no opinion on memory
format.

### Prior terminal threading

The run loop threads the prior iteration's terminal to the next
iteration via `IterationInput.prior_terminal: IterationTerminal | None`.
The planner's adapter-controlled `RoleRunner` (or a pre-step in the
executor) reads this field and does whatever memory work it needs —
deterministic file writes, LLM synthesis, nothing at all.

```python
prior_terminal = None
for iteration in range(max_iterations):
    terminal = await workflow.run(
        IterationInput(..., prior_terminal=prior_terminal)
    )
    record = build_record(terminal, ...)
    commit(record, ...)
    prior_terminal = terminal
```

### Memory directory convention

`plugin_dir / "clo" / "memory"` is a **convention**, not a framework
contract. Adapters that want persistent memory write there; the framework
neither creates, inspects, nor destroys it. The directory is documented
alongside `output_dir` as a reserved path the adapter may use.

### Default adapter behavior

The framework's default adapter (`CLISubprocessAdapter`, via
`BasePlatformAdapter`) handles memory in its planner's `RoleRunner`:

1. Read `prior_terminal` from input.
2. Deterministically project lessons / failed directions.
3. Append to `lessons.md` / `failed_directions.md` in the memory
   directory.
4. Run the planner LLM call.

### Adapter freedom

- **comfy-opt**: deterministic append of pre-distilled fields from
  evaluator envelopes into structured `memory/*.yaml` at planner-start.
  Cross-iteration synthesis happens inside the planner LLM call.
- **Adapters with no memory**: don't read or write state between
  iterations. Nothing in the framework asks them to.
- **Adapters with LLM-mediated memory**: use `classified_run` or their
  own `RoleRunner` inside the planner's pre-step.

### Last-iteration edge case

After the final iteration, there is no planner run, so the last
terminal's memory is never processed. This is correct: memory is a
working cache for future planning, not a permanent record. The commit
message is the permanent record. `clo lessons` can read from commit
history for the complete picture.

## Consequences

- No memory hook on the adapter Protocol. One fewer hook to implement,
  override, or no-op.
- The planner's `RoleRunner` is the natural extension point for
  adapter-specific memory behavior.
- `clo lessons` reads `lessons.md` for `CLISubprocessAdapter`-based
  plugins. Adapters with different formats ship their own `clo lessons`
  integration.
- The framework provides primitives, not policy: no `drive_transform`
  helper, no memory-summarizer Role slot, no framework-mandated memory
  hook (ADR-0011).
- The pattern is consistent with ADR-0010: workflow models decisions,
  run loop models persistence, and a Role's internal step is owned by
  the Role.
