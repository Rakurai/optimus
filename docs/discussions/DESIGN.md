# Meta-Layer Design

**Status:** working design notes for the layers above Optimus, to guide further planning. Not a specification and not canonical. Optimus neither implements these layers nor reserves interfaces for them, and [the PRD](../PRD.md) owns what Optimus does. Captures the discussion, the research it is grounded in, and the open questions.

---

## 1. Component model

Three tiers over the executor, plus a cross-cutting provenance model.

| Module | Responsibility | Interface (consumes → produces) | Tier | Status |
|---|---|---|---|---|
| **Executor (Optimus)** | Pursue one delegated goal through a bounded sequence of tries, or make one directed change | target branch, goal, scope, budget → recorded tries and candidate revisions in Git (PRD O2, O3) | 0 | partly built |
| **Domain plugin** | Domain: intervention vocab, observables, run/eval, seed+variance discipline, domain confidence priors | the [plugin contract](../plugin-contract.md) | 0↔1 | specified; implementation partial |
| **World model (KG)** | Beliefs: immutable evidence + mutable derived knowledge, each with provenance + confidence | query(research context, theory confidence, gaps) ↔ update(evidence, recompute derived) | 1 | sketch (ontology deferred, case-driven) |
| **KG updater** | In-loop trusted ingest + derivative recompute | recorded tries and progress events (PRD G1, C3) → KG mutation (idempotent on commit id) | 1→0 | proposed; not built |
| **Confidence fn** | evidence → theory confidence ∈ [0,1] | `theory_confidence(theory, evidence) → float` | 1 | interface agreed; v1 heuristic, learned later |
| **Seeding / prior admission** | Admit docs / user priors / migrated KG with provenance + initial confidence + transfer discount | `admit(source, claims, provenance) → belief nodes` | 1 (front door) | sketch |
| **Dispatch / objective spec** | metric(s) + mode weight + confidence threshold + research direction + intent + seed-trust | meta → executor/planner. It reaches Optimus only as goal, target condition, scope, budget and caller context (PRD O3, O6, R3). | 2→0/1 | proposed; not built |
| **Decision-value planner** | Score next experiment: `w·EIG + (1−w)·Δobjective − cost` | KG + objective → next plan | 2 (today: the proposer, implicit) | implicit today; explicit deferred |
| **Verification step** | Convert a sharp belief into a committed decision via a falsification-capable test | `verify(claim) → verdict + commit/reject` | 2 (executed via verify intent) | likely collapses (§4) |
| **Portfolio allocator** | Allocate risk/effort across branches & intents; fork/switch/stop; set thresholds + seed-trust; prune | dispatches runs; reads cross-branch KG | 2 (top) | deferrable |

**The four tier-boundary contracts proposed to carry the system (none is built):** the dispatch spec (Tier 2→0/1), the recorded try and optimization records plus progress events (0→1, the KG updater's contract surface, specified by PRD G1 and C3), the KG query (1→2 planner), and `theory_confidence` (the swappable heuristic→learned seam inside Tier 1).

---

## 2. Decision-value formulation

One valuation, not two subsystems. A candidate experiment's value:

```
value = w · E[information gain]  +  (1 − w) · E[Δ objective]  −  cost
```

- **`w` (mode weight)** is set by the dispatched objective: *artifact-primary* (pragmatic leads, understanding instrumental) vs. *knowledge-primary* (epistemic leads). Open question whether knowledge-primary is a real terminal objective or only a degenerate weighting (§5).
- **Intents map onto the valuation** by where uncertainty lives: discover maximizes information about *structure*; tune maximizes objective within fixed structure; verify spends information budget to resolve one high-leverage structural claim.
- **The science→engineering transition is emergent**: as structural uncertainty collapses, `E[information gain]` for structural probes drops and the objective term dominates.
- Today this valuation is **implicit in the proposer**. The explicit form is a meta-layer concern; the proposer is an adequate stand-in until branches accumulate enough that principled allocation pays off.

---

## 3. Research grounding

The parallels below are the common ground for applying existing work. Each grounds a specific design element; cite them when designing that element.

| Concept in our system | Established work | What it grounds |
|---|---|---|
| Act-while-learning tension (the whole thesis) | **Dual control** (Feldbaum, 1960–61) | Why this is one controller with two value terms, not two tools |
| The epistemic value term | **Value of information / Bayesian optimal experimental design** (Lindley 1956; Chaloner & Verdinelli 1995; Foster et al. on variational/deep EIG) | Scoring discovery and diagnostic experiments; "which experiment to run next" |
| Verify ≠ discover | **Exploratory vs. confirmatory** methodology; **sequential testing** (Wald SPRT) | The verification step's falsifiability standard and stopping rule |
| Structural vs. parametric uncertainty | **Structure learning vs. parameter estimation** in graphical models (Koller & Friedman) | The discover/verify (structure) vs. tune (parameter) split |
| Cross-problem / cross-branch transfer | **Transportability** (Pearl & Bareinboim) + **Independent Causal Mechanisms** (Schölkopf et al.) | The migrated-knowledge transfer discount; when a verified relation carries to a new graph |
| Bounded instrumental model-learning | **Model-based RL**; model-bias / compounding error (e.g., PILCO) | "Learn only what matters to act"; why over-trusting seeds is dangerous |
| Portfolio / branch health | **Lakatos research programmes** (progressive / degenerative) | The allocator's prune/continue narrative — diagnostics, not KG facts |
| Retraction & rebuild | **Truth maintenance** (JTMS — Doyle; ATMS — de Kleer) | Retract a commit → drop KG node + recompute derived knowledge |
| Planner concepts over low-level traces | **Causal abstraction** (Rubenstein; Beckers & Halpern; Geiger interchange interventions) | node/subgraph/target-local models; validating a planner-level variable is realized by a subgraph |
| Intermediate-variable reasoning | **Causal mediation analysis** (Pearl; Imai; VanderWeele) | "Does B mediate C"; controlled vs. natural effects (incl. mocking an LLM = controlled direct effect) |
| Expensive stochastic evaluation | **Design & analysis of computer experiments** (Sacks et al.); **Causal Bayesian Optimization** (Aglietti et al.) | Surrogate/GP emulation + sequential design for the agentic (non-deterministic) regime; CBO inside a topology-frozen branch |

A note from the executable-graph discussion that reframes the causal work: for deterministic, seed-pinned artifacts (e.g., ComfyUI), the dataflow graph **is** the causal skeleton (no structure discovery needed), and counterfactuals are **computable by re-running with the same seed**. This promotes the deterministic regime a full rung of Pearl's hierarchy and confines measurement error to the VLM evaluator. The agentic/frontier-LLM regime is the harder, sampled case; keep the two regimes distinct rather than forcing one causal model over both.

---

## 4. World model design

- **Immutable evidence vs. mutable derived.** Observations, hypotheses, verdicts, metrics are matter-of-record (never edited; removed and rebuilt on retraction). Theories, heuristics, questions are distilled over evidence and versioned. "Fast evidence, slow consolidation."
- **Confidence.** `theory_confidence(theory, evidence) → [0,1]`, continuous, dynamically computable from the weight of connected evidence. v1 = a **handwritten heuristic, literature-based, not arbitrary**; later a **learned** representation, possibly per-adapter-domain. The interface is fixed so the implementation can be swapped. The confidence threshold required to act is task/stakes-dependent and is a dispatch knob; falling below it triggers targeted verification, which is itself a planning sub-problem (which evidence raises the most load-bearing theories above threshold).
- **Provenance + transfer.** Every claim is tagged with origin and context-of-validity. Verified-in-context > migrated (apply a transfer discount scaled by structural similarity — this is transportability) > documentation (authority claim, general, possibly stale) > user-asserted. Seeded claims enter at the *belief* rung — actionable but unverified — and are promoted only by passing through experiments. Seeding **redirects** exploration (open discovery → directed verification); it does not replace it.
- **Anchoring is the failure mode.** Over-trusting seeds causes under-exploration and inherits the seed's errors (model bias). The decision-value must give **extra epistemic credit to verifying high-leverage unverified beliefs.** "Seed trust" is a per-mode, per-stakes knob set by the allocator, not a fixed property of the KG.
- **Adapter vs. meta epistemic split.** Confidence and seeding live in the KG layer (Tier 1), but the adapter contributes domain priors/weights. *How much* epistemic machinery is domain-specific vs. domain-general is open (§5) and determines who builds what.

---

## 5. Verification: the collapse hypothesis

The verification step looks like the scariest unknown but probably **collapses into machinery we already have**: "verified" = **confidence crossed the task threshold via *confirmatory* evidence.** If that holds, verification is not a new subsystem — it is the confidence-threshold mechanism run with high-falsification-power experiments. What remains genuinely new to define is small and local:

1. **A quantitative prediction schema** — a theory must commit to a direction *and* a minimum effect magnitude so an experiment *can* come back negative.
2. **Confirmatory vs. exploratory evidence weighting** in the confidence function — a strong test that could have failed and didn't counts more than a weak one.

Resolving these likely dissolves the "verification gate" into an annotation on the planner + confidence fn rather than a module.

---

## 6. Open questions, ranked by definition-risk

| Question | Uncertainty | Depends on it | Approach |
|---|---|---|---|
| Verification residual (prediction schema + confirmatory weighting) | medium | the science→engineering handoff | pressure-test the §5 collapse first |
| Migrated-knowledge **transfer discount** (structural-similarity scoring) | high | cross-problem seeding only | deferrable — single-problem first; grounded in transportability |
| **KG ontology** / evidence-confidence-theory data model | high, but **method is set** | pervasive | build the casebook (§7), let cases drive schema |
| **Adapter-vs-meta epistemic split** | medium | *who builds what* (coordination, not just technical) | decide early |
| Explicit decision-value valuation (EIG over causal theories) | high | planner quality | deferred — the proposer stands in |
| Portfolio allocation policy | high | multi-branch only | deferred — human/trivial policy early |
| Knowledge-primary as a terminal objective vs. degenerate weighting | medium | whether the allocator represents knowledge as a terminal good | decide when defining the allocator |
| Multi-user / cross-instance **KG merge** | high | a problem we don't have yet | explicitly out of scope; provenance tagging keeps it tractable later |

---

## 7. Next artifact

A **causal experiment pattern casebook**, not a schema. For each representative case (drawn from comfy-opt but written generally): workflow/graph context, intervention, manipulated vs. controlled variables, intermediate observations, terminal outcomes, side effects, plausible causal interpretation, confidence level, suggested next experiment, and whether the case is node-/subgraph-/target-local, branch-locked, or exploratory. The casebook is the disciplined way to attack the KG ontology without schema-first design.

---

## 8. Design principles (the stances to hold)

- **Primitives, not policy.** Optimus exposes clean seams; it does not encode research strategy.
- **One controller, emergent modes.** Don't build separate science and engineering subsystems; expose regimes of one decision-value.
- **Understanding is instrumental and bounded** by its expected value to the objective (except in any knowledge-primary mode).
- **Machine zone vs. planner zone.** Structured metadata → machine-readable records (the PRD specifies their content, not their encoding); human-legible narrative → prose. Don't cross them.
- **Schema-first is an antipattern.** Reserve seams and names; let cases drive ontology.
- **The autonomy unit is a sequential line of work within one delegated goal.** Optimus owns that line and reports how it ended. The caller decides what to adopt, and the meta-layer owns which direction to pursue and all cross-branch decisions.
- **Keep the two evaluation regimes distinct** — deterministic (exact counterfactuals) vs. sampled (surrogate + variance) — rather than forcing one causal model over both.
