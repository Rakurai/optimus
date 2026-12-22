# Vision

**Status.** This is the vision for the scientific workflow that sits above Optimus. It is not canonical and approves nothing. Optimus neither implements these layers nor reserves interfaces for them. [The PRD](../PRD.md) owns what Optimus does: it commissions a bounded line of work for a caller, and the caller decides what to adopt. Nothing here is a requirement on Optimus.

## What we are building

A system that **improves an arbitrary executable artifact toward a goal** — turning knobs, changing structure, swapping components — in a closed loop. The artifact can be a ComfyUI workflow, an agentic pipeline, or generic code; adapters supply the domain specifics. The defining feature is that **understanding the artifact is part of the job**: you usually cannot optimize a system you do not understand, and the understanding you build should outlive the single problem that motivated it.

## The core thesis

This is **one decision-making and information-gathering system built over a mode-agnostic executor**, not two tools. The executor is **Optimus**: a closed-loop optimizer that runs a bounded, sequential line of work toward a goal the caller sets, or makes one directed change. Everything above it is a layer that decides *what to explore* and *what to believe*.

The reason it is one system and not two is grounded in a well-understood control problem: **dual control** (Feldbaum). A controller acting on an unknown system must simultaneously *act well* and *learn the system*, and the action that teaches you the most is rarely the action that pays off most right now. Every experiment therefore has two kinds of value:

- **Epistemic value** — how much it reduces uncertainty in our model of the artifact.
- **Pragmatic value** — how much it directly improves the objective metric.

"Exploration to understand" and "verify-then-tune" are not two methodologies; they are these two value terms with the weights set differently. The apparent conflict between them is the ordinary explore/exploit tension inside one objective.

## Three regimes, one controller

As uncertainty resolves, the system slides between three regimes without a hard mode switch:

- **Discover** — resolve *structural* uncertainty: how does this system behave, what controls what. Output: transferable knowledge.
- **Verify** — a sharp structural belief ("I have firm reason to believe X works") is put to a falsification-capable test. Output: a committed structural decision.
- **Tune** — *parametric* uncertainty within an accepted structure. Output: the optimized configuration.

The transition is **emergent**: as structural uncertainty about a region collapses, the epistemic value of probing it drops and pragmatic value takes over. Same equations, different regime — like laminar vs. turbulent flow depending on one parameter. That parameter is **where the live uncertainty sits**: structural (discover/verify) vs. parametric (tune). Understanding is **instrumental and bounded** — pursued only as far as it has expected value for the objective. This is model-based optimization, not open-ended science.

## Two stores, because two kinds of output

The science/engineering split is concrete in the storage model:

- **Git** — the *specific artifact lineage*: what was changed, what ran, what resulted. Per-problem; not transferred.
- **Knowledge Graph (KG)** — *transferable knowledge*: observations, hypotheses, verdicts (immutable evidence) distilled into theories, heuristics, and questions (mutable derived knowledge). Cross-problem; the thing worth carrying forward.

You would migrate the knowledge into the next problem but never the artifact. That asymmetry is the whole reason they are separate stores.

## The layering

- **Executor — Optimus.** Mode-agnostic. Pursues **one delegated goal through a bounded sequence of tries**. It ends when the caller's target is met, the budget runs out, or its proposer stops for a stated reason, then reports back. It does not decide whether a result answers the broader question, and it does not choose what to adopt. Usable standalone (a human dispatches a goal) and under orchestration (the meta-layer does). Its world model is simply the branch history its proposer reads — "I tried X, got Y, now I'll try Z."
- **World model + epistemics — the KG.** Beliefs carry **provenance** and a **confidence** computed from their evidentiary basis. Beliefs are actionable but discounted until verified; load-bearing unverified beliefs are high-value verification targets.
- **Decision / orchestration — the meta-layer.** A decision-value planner trades epistemic against pragmatic value; a verification step converts believed-good structural changes into committed decisions; a portfolio allocator distributes effort and risk across branches and intents and prunes unproductive directions.

## Where understanding comes from, and where it goes

The world model rarely starts empty. It is typically **seeded** — from distilled documentation, user priors, or knowledge migrated from a related solved problem — and every seeded claim carries its provenance so the system knows how much to trust it and how hard to work to verify it. Within a single line of work, the proposer's reading of the recorded history is already a minimal implicit world model; the KG is that same function made cross-branch, persistent, and structured.

## Trajectory

- **Today:** Optimus as a bounded, caller-commissioned optimizer. A search ends on a caller-supplied target, an exhausted budget or a stated strategic stop. No KG required. A real standalone tool.
- **Meta-layer (planned):** multi-branch scientific exploration — accumulated, transferable understanding; intent-driven discover/verify/tune; a knowledge graph updated in-loop; portfolio-level planning of experiments → understanding → goal.

Optimus is the primitive. The meta-layer is the scientist that wields it.
