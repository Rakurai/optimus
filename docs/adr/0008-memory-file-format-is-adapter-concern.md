# ADR-0008: Planner research context arrives through tools and prompt, not memory files

## Status

Superseded by ADR-0013. There is no planner and no memory: the conversation learns of prior experiments only from the released projection in its opening turn, and the framework keeps no cross-iteration side-channel (`docs/architecture.md`, The Iteration and Non-Goals).

## Context

The optimus chain's primary stateful actor is the planner: it strategizes
over chain history, decides what to try next, and is the only role that
needs cross-iteration recall. An earlier version of this ADR made memory
"planner-internal state" — the default adapter's planner `RoleRunner` ran
a deterministic pre-step that projected the prior iteration's terminal
into `clo/memory/lessons.md` / `clo/memory/failed_directions.md` before
the LLM call, and a `memory_reader` skill read those files back.

That projection was redundant. Everything the planner needs is already
available through two channels that work identically for v1 (git-backed
history) and for the planned meta-layer (Knowledge-Graph-backed research):

1. **Tools/skills** — `history_explorer` reads the full committed
   experiment lineage (hypotheses, metric movement, the `Lesson:` prose in
   each success commit). The planner queries it directly.
2. **The dynamic prompt** — the run loop already threads the prior
   iteration's terminal to the next iteration via
   `IterationInput.prior_terminal`. The planner's prompt builder renders it
   inline as a "Previous iteration outcome" section for immediate
   orientation.

The markdown projection added a second, lossy copy of data that
`history_explorer` already exposes, plus a `memory_reader` skill, plus a
`_PlannerRunnerWithMemory` wrapper, plus four `git_ops` I/O helpers, plus a
`clo lessons` command — roughly 130 lines of machinery duplicating the
commit log. It also pinned the planner's recall channel to a file format,
which would force a breaking change when the meta-layer's KG-backed
research context replaces git-history queries.

## Decision

The planner's research context arrives **exclusively through tools/skills
and its dynamic prompt**. There is no deterministic memory-file
projection, no `memory_reader` skill, no memory I/O in `git_ops`, and no
memory directory created by `clo scaffold` / `clo init`.

### Prior-terminal threading

The run loop threads the prior iteration's terminal to the next iteration
via `IterationInput.prior_terminal: IterationTerminal | None`. The
planner's dynamic-prompt builder (`agents/prompts.py:format_prior_terminal`)
renders it inline:

- **`SuccessEvalOutput`** → hypothesis, lesson, summary.
- **`FailureEvalOutput`** → hypothesis, diagnosis, revise direction.
- **`AbandonSignal`** → hypothesis, reason, diagnosis.

On the first iteration `prior_terminal` is `None` and the section is empty;
the planner relies on `history_explorer` alone.

### The planner's `RoleRunner` is unwrapped

`BasePlatformAdapter.role_runner(role)` returns a plain `DefaultRoleRunner`
for every role, including `experiment_planner`. There is no special-case
wrapping for memory.

### Adapter freedom (unchanged)

The framework still holds no opinion about cross-iteration state. An
adapter that genuinely needs durable, structured state between iterations
(e.g. an adapter that maintains structured insight files about which
levers it has tried) overrides `role_runner` for the planner and does its
own work before delegating to the inner runner. The
`plugin_dir / "clo" / "memory"` path is no longer created or referenced by
the framework; an adapter that wants it owns its full lifecycle.

### Last-iteration edge case

After the final iteration there is no planner run, so the last terminal is
never rendered into a prompt. This is correct: `prior_terminal` is a
working hand-off to the *next* planner call, not a permanent record. The
commit message — including the `Lesson:` prose section — is the permanent
record, readable via `clo history` / `clo show` and `history_explorer`.

## Consequences

- ~130 lines of memory machinery removed: the `memory_reader` skill, the
  `_PlannerRunnerWithMemory` wrapper and `_project_prior_terminal_to_memory`
  helper, the four `git_ops` memory I/O functions, the `Lesson` /
  `FailedDirection` models, the `clo lessons` command, the `--include-memory`
  flag on `clo apply`, and `clo/memory/` creation in scaffold/init.
- The planner's recall channel is now format-agnostic: tools/skills plus a
  typed terminal. The same channel works for git-backed history (v1) and
  KG-backed research (future) without an interface change — the meta-layer
  injects KG-aware skills via a `role_runner` override.
- No memory hook on the adapter Protocol. One fewer concept for adapter
  authors to learn.
- Consistent with ADR-0010 (workflow models decisions, run loop models
  persistence) and ADR-0011 (framework provides primitives, not policy).
