# Hackathon Review: ISE-Hackathon-BMW-2026 vs. CLO

_Historical background, not canonical. This comparison was written against an earlier arrangement of `clo` (a workflow graph of Roles with skills), so its statements about `clo` internals may no longer hold. It approves nothing. `docs/intent.md`, `docs/architecture.md` and `docs/FUTURE.md` govern._

This document compares the hackathon prototype (Team "Feedback Loop" in
`ISE-Hackathon-BMW-2026`) against the current CLO implementation to identify
ideas that were lost, oversimplified, or intentionally generalized during the
transition.

## Context

The hackathon prototype demonstrated a **closed-loop prompt optimization system
for BMW repair-order PDF extraction**. It ran on Microsoft Agent Framework,
used git as a history store, and achieved a documented score improvement from
0.4183 to 0.8413 F1 in live runs. CLO generalizes this into a
domain-agnostic CLI tool that optimizes any LLM-based plugin.

---

## What CLO preserved well

| Concept | Hackathon | CLO |
|---------|-----------|-----|
| Git as state store | Commit messages store metrics, diagnosis, diff | CLO-* trailers encode full experiment lineage |
| Agent Framework graph | 6-node optimizer workflow | 5-executor linear pipeline |
| LLM-driven diagnosis | `eval_reasoning` executor analyzes failures | `failure_analyst` agent with skills |
| History-aware proposals | `load_history` reads last 5 commits | Full experiment history parsing, stall detection |
| Promote/reject gating | Terminal branch nodes in workflow graph | Outer loop in `run_loop.py` with metric comparison |
| Candidate isolation | Writes candidate prompt, re-evals, restores on reject | Git worktree per experiment, clean teardown |

CLO's git lineage (structured trailers, branch-per-run, immutable commits) is
**more sophisticated** than the hackathon's plain commit messages. The stall
detection, stop conditions, and resumability are genuine improvements.

---

## Ideas that were lost or oversimplified

### 1. Per-field evaluation breakdown

**Hackathon**: The evaluation harness computed field-level precision, recall,
and F1 by flattening nested JSON into dot-notation keys
(`sections.0.header.customer_name`). The `eval_reasoning` LLM received:

- Per-document scores
- Per-field aggregation (which fields fail most)
- Percentile filtering (bottom/top N% worst/best fields)

This gave the LLM a precise diagnosis surface: "the `vin` field fails in 4/6
documents because OCR mangles dashes."

**CLO**: Evaluation is delegated to an external evaluator subprocess that
returns `EvaluationResult` with `aggregate_metrics` (e.g., `{field_f1: 0.78}`)
and optional `failure_modes`/`failure_summary` strings. The failure analyst
agent sees aggregate numbers, not field-level breakdowns.

**Impact**: The hackathon's optimizer could make targeted prompt edits
("improve VIN normalization rules") because it saw exactly which fields
were failing. CLO's failure analyst works with coarser signal.

**Recommendation**: The `EvaluationResult.details` field exists but is
unstructured (`dict[str, object]`). Define a convention (or schema) for
evaluators to report per-case and per-field breakdowns, and surface that
detail to the failure analyst agent's prompt.

### 2. Structured diagnosis as a typed message

**Hackathon**: `eval_reasoning` produced a `Diagnosis` dataclass with
structured fields. This was passed directly to the `propose_prompt` executor
as part of an `OptimizerInput` message — the proposer received the diagnosis
as data, not prose.

**CLO**: The failure analyst produces a `FailureAnalysis` model
(`root_causes`, `failure_modes`, `metric_analysis`, `recommendations`), but
these are text strings. The experiment planner receives them as
`AnalysisResult.analysis` — a serialized blob. The structured nature of the
diagnosis is partially lost in the handoff.

**Recommendation**: Ensure the experiment planner's prompt explicitly
decomposes `FailureAnalysis` fields rather than treating it as a single text
block.

### 3. Batch evaluation over all test cases

**Hackathon**: The `batch_eval` executor ran the extraction pipeline on
**all 6 test PDFs**, collected per-document scores, and aggregated. The
optimizer saw not just the final F1 but which documents improved or regressed.

**CLO**: The evaluator subprocess is a black box. CLO calls it once and
receives aggregate metrics. Whether the evaluator internally runs multiple
test cases is the evaluator's business — CLO doesn't see per-case results.

**Impact**: The hackathon's per-document breakdown let the optimizer reason
about "document 3 regressed while others improved — the change helps tables
but breaks single-section invoices." CLO's optimizer can't do this unless the
evaluator volunteers the detail.

**Recommendation**: Standardize a `per_case` key in `EvaluationResult.details`
so evaluators can optionally report case-level breakdowns. The failure analyst
prompt should reference this when present.

### 4. Flattened JSON comparison for scoring

**Hackathon**: `flatten.py` recursively converted nested dicts into
dot-notation key-value pairs for comparison. This is a genuinely useful
algorithm for structured-output evaluation — it handles nested objects, arrays
with index alignment, and case-insensitive matching.

**CLO**: No equivalent utility. Evaluation logic lives entirely in the
user-provided evaluator script.

**Recommendation**: Ship `flatten_json` and `field_level_f1` as a utility
module (e.g., `clo.eval_utils`) that evaluator authors can import. This
lowers the bar for writing evaluators and standardizes a pattern the hackathon
proved effective.

### 5. Promote/reject as explicit workflow branching

**Hackathon**: The optimizer workflow had a conditional edge after
`evaluate_candidate` — routing to either `promote_prompt` (commit + update
prompt file) or `reject_prompt` (restore original). This made the decision
visible in the workflow graph.

**CLO**: Promote/reject logic lives in `run_loop.py` (the outer loop), not in
the Agent Framework graph. The workflow always completes linearly; the outer
loop decides whether to commit.

**Impact**: This is a reasonable design choice — the outer loop owns git
state, so it should own the commit decision. The workflow yields one of
three typed terminals (`SuccessEvalOutput | FailureEvalOutput |
AbandonSignal`); the run loop's terminal dispatch performs the
conditional finalization the hackathon's branch did, off the workflow
graph.

**Recommendation**: None. The decision structure lives in the run loop
where the persistence concerns it gates already live (ADR-0010).

### 6. Explicit "no raw OCR" design decision

**Hackathon**: The optimizer deliberately did **not** pass raw OCR text to the
proposer LLM. The diagnosis was the only bridge between eval results and
prompt proposals. This was a documented scope decision that kept token budgets
manageable and forced the diagnosis to carry the load.

**CLO**: There's no equivalent constraint. The failure analyst and experiment
planner can access surfaces via `surface_reader` skill (they can read the full
prompt file, config, etc.). This is more powerful but also more token-hungry.

**Recommendation**: Not a regression — CLO's approach is more general. But
consider adding a policy-level toggle for "lean mode" that restricts agents
from reading surface contents and forces them to work from metrics + diagnosis
only.

---

## Ideas CLO intentionally generalized

These are cases where the hackathon was domain-specific and CLO correctly
abstracted, but the generalization may have made the default path harder:

| Hackathon | CLO | Trade-off |
|-----------|-----|-----------|
| Hardcoded PDF extraction pipeline | PlatformAdapter + runner/evaluator scripts | Correct, but evaluator authoring is now a user burden |
| System prompt as only surface | Manifest declares arbitrary surfaces | Correct, but agents must reason about multi-surface changes |
| 6 ground-truth PDFs in `data/` | User provides test cases in evaluator | Correct, but no scaffolding for test data management |
| Tesseract OCR + PyMuPDF | Not CLO's concern | Correct — domain logic belongs in the plugin |
| Azure AI Foundry eval runner | CLISubprocessAdapter (built-in two-script contract) | FUTURE.md plans Docker + in-process adapters |

---

## Ideas from the Skill Builder team (not carried forward)

The second hackathon team ("Skill Builder") built a system to **transform
interview transcripts into auto-generated agent skills via knowledge graphs**.
This is conceptually related to CLO's skills system but was not carried
forward. The team used:

- LLM-based transcript analysis to extract procedural knowledge
- Knowledge graph construction from extracted steps
- Auto-generation of Agent Framework skill definitions

CLO's skills are hand-written factories that close over iteration context
(ADR-0004). There's no knowledge-graph or auto-generation component. This
is likely the right call for v0.1 — auto-generated skills are a v2+ concern
(noted in FUTURE.md as "coding-agent interfaces").

---

## Summary of action items

| Priority | Item | Effort |
|----------|------|--------|
| High | Define `per_case` and `per_field` conventions for `EvaluationResult.details` | Small |
| High | Surface detail breakdowns in the failure analyst prompt | Small |
| Medium | Ship `clo.eval_utils` with `flatten_json` and `field_level_f1` | Small |
| Medium | Pass structured `FailureAnalysis` fields explicitly to experiment planner | Small |
| Low | Consider "lean mode" policy toggle for token-constrained runs | Medium |
