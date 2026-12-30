# Optimus · Autonomous exploration

**Agreed PRD · Reduced scope**

An operator or another caller delegates one goal, sets limits and receives a record of what was tried, what the evidence supports and why work ended. The operator decides what to adopt. Optimus can work without Trellis. Loam and Trellis can work without Optimus.

The first strategy pursues one bounded sequence of experiments. A strategy can revisit a previous result. Its choice of basis has no effect on another caller's selection. Retain a small `clo` command line for testing exploration, integration, inspection and stop without Trellis. Optimus owns model choices, credentials and limits for its reasoning agents.

## Requirements

**O1 · Accept a mandate.** Accept a starting point, goal, scope and finite try budget. Allow inputs, samples per try, sampling controls, an initial idea, context, rubric, objective, conditions and references. Keep pursuing a supplied first idea until a try succeeds or the search ends. Preserve what the caller authorized. Explain incompatible or incomplete criteria before spending a try. An objective guides improvement. Only explicit conditions authorize a target verdict.

Integration is an exploration that brings an idea from a donor to a recipient. Keep both sources identifiable. Expose conflicting criteria for the operator to resolve without silently choosing one. Record the donor as a reference when used in construction. Neither the donor nor the recipient is overwritten.

**O2 · Learn from each try.** Choose a basis and intervention, state why it might help and identify relevant evidence. Commission ordinary project operations. Keep proposal and independent interpretation distinct. Compare the actual edit with the intended intervention. Consider missing evidence, sample variation and alternative explanations. Show how the lesson informed the next choice, a return to an earlier basis or a strategic stop. Make domain guidance available without requiring domain-specific search rules.

The proposer uses the same adapter catalog and read-only rubric guidance as Studio. It chooses parameters, outputs and useful summaries with a typed tool. Optimus resolves file labels to reference material and preserves the approved criteria.

**O3 · Assess evidence.** Preserve the mandate's conditions and their definitions. Additional questions may be introduced within scope. Explicitly observing earlier work creates new, dated evidence. Include the new questions and answers in reassessment of the affected try. Keep the original assessments intact. Only an explicit addition applies to future tries. A conclusion identifies the answers used, aggregation and resulting value, objective, verdict and rationale. Explain reassessment. Repeated judgments do not create new samples.

All required conditions must hold on the same completed try. A completed construction with no required execution evidence cannot establish a successful try. A failed condition means unmet. Otherwise insufficient evidence means inconclusive. With no conditions report no target verdict. Retain the last completed assessment even when work stops or the caller chooses a different result.

For a relative target, obtain a fresh comparable baseline on the starting artifact before spending a try. Report a missing or undefined comparison. Absolute targets require no baseline.

**O4 · Bound and stop work.** Each started try consumes one slot, including a failed construction. Builder corrections within one construction, samples and a baseline consume no extra try slots. Retrying a failed card in Trellis is independent of the search and cannot change its recorded tries or slot count. Respect the overall budget and limits on commissioned work. End on target attainment, exhausted budget, a reasoned strategic stop, operator stop or a halting failure. Preserve attainment on the final slot. Distinguish a candidate failure that permits another try from unavailable infrastructure.

Closing Studio leaves the exploration running. A returning caller can inspect and stop it. Stop prevents further commissions and requests cancellation of active tries, independent observations and the baseline run. Loam can finish attached scoring of available baseline results. Other callers remain unaffected.

**O5 · Report without adopting.** Record the mandate, start and end times, ordered tries, bases, prescriptions, reasons, project results, lessons, usage, timing, limitations and stop reason. Retain failures, partial results and interruption history when available. Keep completed reasoning readable alongside project evidence without a live model. Identify the starting artifact when present and all completed alternatives, including unscored ones. Do not rank them for adoption, move a Trellis tab or reserve a project location.

## Acceptance examples

- Try two regresses. Try three builds from try one and explains why. A correction during try three consumes no fourth slot.
- A donor criterion conflicts with a recipient criterion. The operator retains both under distinct names. One improves and the other is unavailable. Optimus cannot claim attainment.
- Stop during a later try and reopen. Earlier alternatives remain available. A later observation changes the current display but leaves the recorded conclusion and evidence selection intact.

## Revision from the current PRD

Retain the experimental intent of [O3, O6, R1–R2 and S1–S4](history/mvp-PRD.md), including bounded learning and operator choice. Transfer general artifact work, execution, observation, aggregation and project inspection to Loam. Transfer tab navigation and adoption presentation to Trellis. Keep only exploration-specific progress, budgets, interpretation and records here. The standalone product offers exploration and inspection of its reasoning. Other search strategies, cross-project scientific knowledge, portfolio management and agent swarms are future research.
