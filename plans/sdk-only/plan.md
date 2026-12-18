# Finish the SDK experiment contract

**17 December 2026 · In progress** · [Story](../../docs/stories/sdk-only/story.md) · [Agreement](spec.md) · [#99](https://github.com/Rakurai/optimus/issues/99)

Use `feature/sdk-measurements/main` from the reconciled default branch after [#111](https://github.com/Rakurai/optimus/pull/111). The earlier adapter slices establish useful cases. Verify each against the simplified loop before counting it as delivered.

## 1. How should the conversation get feedback?

**[Spike #100](https://github.com/Rakurai/optimus/issues/100) · Accepted · Agreement §1**

Keep [directed feedback](../../docs/stories/sdk-only/story.md#feedback-decision). Preserve distinct failure handling for an interrupted stream and a candidate that changes after measurement. Test repairs with ignored trace files present.

## 2. Prove what reaches the platform

**In progress · Depends on 1 · Agreement §§1–3**

Reopen the platform work in [#108](https://github.com/Rakurai/optimus/issues/108) with a fresh design. First recover the behavior from [#101](https://github.com/Rakurai/optimus/issues/101) and [#105](https://github.com/Rakurai/optimus/issues/105) that the current SDK loop still lacks. Use typed hooks, role-free Check, bounded corrections and actual execution identities. Bind the commit to the pre-run files. Prove a real edit, refused edit, changed input and retained result. Use one comparison for each distinct integrity decision.

Then exercise recipient inputs, unjudged media and unusable measurements against the same platform. Verify configuration validation independently of a platform's explicit scaffold probe. Exercise runner and evaluator through distinct child processes. Document the contract and available evidence in one place. Avoid speculative extension points and duplicate test matrices.

### Freeze the adapter interface for parallel development

Verify the standalone and failure cases in [agreement §3](spec.md#3-what-constitutes-a-measurement--r2-r5) before moving to reader changes. Document the adapter interface, hook signatures, identity, output ownership, environment, metrics, constraints, evidence and error behavior together. Install the producer and a separate reference platform in a clean environment. Check real discovery, standalone output and failure, a correction, repair and the resulting measurement with the scripted SDK and offline workload. Verify actual child inputs and a stale-install rejection.

After independent review and green checks, publish the exact tested feature revision with the adapter contract. Consumer development can then proceed against that revision. Coordinate any further breaking change. Keep full producer verification and release ahead of the consumer merge.

## 3. Follow one measurement into Git and back

**After 2 · Agreement §§3–4**

Use current-format records. Make a run and its baseline discoverable. Verify actual repair counts on a successful measurement and on exhaustion. Record the full comparison revision and the complete prior metric vector from the same measurement. Show the actual diff from that revision. Verify the A → C case after a clone, continuation and apply, in both CLI formats. Keep an ineligible result visible and an absent artifact distinguishable from a missing score. Retain the hypothesis and lesson when supplied. Drop any placeholder explanations.

## 4. Verify failure and interruption

**After 3 · Agreement §§1, 5**

Check typed command outcomes and released diagnostics at their existing boundaries. Include an interrupted SDK stream, a good reply followed by disconnect, a changed measured input and an operator interrupt. A failed conversation or uncertain integrity must not yield a scored commit. Verify retention and restart after an interrupted attempt. Keep only cases protecting distinct failures.

## 5. Verify the supported authoring route

**After 2–4 · Agreement §§2, 6–7**

Check the current generator and invoice example against the installed CLI. Reuse the checks from #111 where still applicable. Verify that active controls and examples match runtime behavior. Account for remaining mechanisms and tests by the current caller and the specific defect each prevents. Reconcile the durable docs when implementation settles.

## 6. Verify the installed release

**Depends on 1–5 · Agreement §7**

**Optimus owns this gate.** Install the distribution in clean supported Python 3.12 and 3.13 environments. Verify executable, package origin, revision and resolved adapter class with a stale-install negative control. Exercise the built-in path, explicit class and installed entry point. Run the realistic offline reference and current-format cases through the CLI, including scaffold checks, standalone evaluation, a repaired SDK experiment, fresh clone and restart. With the installed reference platform, run standalone evaluation without an analyst or optimizer settings. Confirm success with unjudged media, an accessible file and no score. Break the evaluator and require a nonzero error. Give optimization the same unscored output with a required objective and verify it cannot become a measurement. No sibling checkout, new consumer pin, live service or external model is needed.

Recheck the [workflow](../../docs/agents/workflow.md) and current authorization at each boundary for affected checks, full offline validation and merge authority. Require green checks, independent whole-feature review on current base and head covering R1–R6, no unresolved deviations and engineer review of intent and cross-project contract changes. Publish the release only after approval. Verify that its adapter contract matches the reviewed feature revision or record the coordinated changes.

**Consumer merge follows release.** The consumer owner installs and verifies the exact released revision and actual adapter in isolation, rejects a stale install and repeats standalone evaluation and a bounded SDK experiment with offline platform substitution on an imported target. Require a real objection, corrected file, distinct attempts and measured commit. Have the GUI read that same repository, including the A → C comparison, run, baseline, constraints, output location, missing media and bounded abandonment diagnostics. Compare against Git and CLI. Record this part of R4 separately before calling the port complete.

## Separate work

The [roadmap](../roadmap.html#k-value) keeps model usefulness distinct from mechanics. Calibrate a task with a known effective edit and held-out cases before any separately approved unaided run. Keep score tuning, hosted isolation and egress, other providers, live accounting, active cancellation, concurrency, long-history strategy, session resume and checkpointing out of this release. Recheck version-specific transport assumptions when the SDK pin changes.
