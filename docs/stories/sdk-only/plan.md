# Finish the SDK experiment contract

**17–18 December 2026** · [Story](story.md) · [Agreement](https://github.com/Rakurai/optimus/blob/a2ff94f413016ba00c524bccff0df2ddc2abe101/plans/sdk-only/spec.md) · [#99](https://github.com/Rakurai/optimus/issues/99)

The work builds on the simplified loop from [#111](https://github.com/Rakurai/optimus/pull/111).

## 1. How should the conversation get feedback?

**[Spike #100](https://github.com/Rakurai/optimus/issues/100) · Accepted · Agreement §1**

Keep [directed feedback](story.md#feedback-decision). Preserve distinct failure handling for an interrupted stream and a candidate that changes after measurement. Test repairs with ignored trace files present.

## 2. Prove what reaches the platform

**[#108](https://github.com/Rakurai/optimus/issues/108) · Integrated by [#121](https://github.com/Rakurai/optimus/pull/121) · Agreement §§1–3**

### Freeze the adapter interface for parallel development

Use the [adapter contract at 78e16a7](https://github.com/Rakurai/optimus/blob/78e16a739aa4a9ee17df3054425ce88c9a62fae9/docs/adapter-interface.md) for parallel development. Independent review and [installed verification](https://github.com/Rakurai/optimus/issues/99#issuecomment-7831109421) covered role-free Check, recipient inputs, correction, repair, retained attempts, standalone media and failure handling. Coordinate any breaking change. The producer release and installed consumer check still precede consumer integration.

## 3. Follow one measurement into Git and back

**[#122](https://github.com/Rakurai/optimus/issues/122) · Integrated by [#129](https://github.com/Rakurai/optimus/pull/129) · Agreement §§3–4**

The [reader](https://github.com/Rakurai/optimus/blob/39e2d435060dcf3fb953ae16ef4f6d52525b0c55/docs/architecture.md) lists runs and baselines. A clone preserves the comparison revision, scores and vectors even without local media. Verified A → C against Git while B stays visible, then apply and continuation with a local run branch.

## 4. Verify failure and interruption

**[#130](https://github.com/Rakurai/optimus/issues/130) · Integrated by [#134](https://github.com/Rakurai/optimus/pull/134) · Agreement §§1, 5**

Verified a failed SDK disconnect, typed abort reasons, halt and interrupt recovery, marker boundaries and retained evidence. The [command outcomes](https://github.com/Rakurai/optimus/blob/9f2398d3992e5e0803bf9d39d1c89247776f2c53/docs/architecture.md) distinguish a stopped run from a completed one even at exit zero.

## 5. Verify the supported authoring route

**[#135](https://github.com/Rakurai/optimus/issues/135) · Integrated by [#144](https://github.com/Rakurai/optimus/pull/144) · Agreement §§2, 6–7**

[Installed authoring checks](https://github.com/Rakurai/optimus/issues/141) verified both generated and invoice examples, real zero scores, broken children, invalid layouts and existing-file protection. The author guide distinguishes a measured example from a plugin whose editable surface can change its score.

## 6. Verify the installed release

**[#145](https://github.com/Rakurai/optimus/issues/145) · Verified at a2ff94f · Agreement §7**

Clean Python 3.12 and 3.13 installations matched the reviewed source and rejected a stale wheel. Offline checks exercised the built-in adapter, an explicit class and a separately packaged entry point. The reference platform retained unjudged standalone media without an analyst or optimizer settings. A broken evaluator failed the command. A missing required objective stopped optimization without recording a measurement. The installed CLI also ran corrections and repairs, a fresh clone and an interrupted run followed by restart.

Before release, follow the [workflow](../../agents/workflow.md) for green checks, independent review against the final base and head, engineer review of intent and the adapter contract, and explicit merge approval.

**Consumer merge follows release.** The consumer owner installs and verifies the exact released revision and actual adapter in isolation, rejects a stale install and repeats standalone evaluation and a bounded SDK experiment with offline platform substitution on an imported target. Require a real objection, corrected file, distinct attempts and measured commit. Have the GUI read that same repository, including the A → C comparison, run, baseline, constraints, output location, missing media and bounded abandonment diagnostics. Compare against Git and CLI. Record this part of R4 separately before calling the port complete.

## 7. Skip an unchanged repair

**[#146](https://github.com/Rakurai/optimus/issues/146) · Integrated by [#150](https://github.com/Rakurai/optimus/pull/150) · Agreement §§2–5, 7**

An unchanged repair consumed a turn without repeating the failed execution. The runner saw inputs 0 and 7 once each. A real edit with an unchanged score still counted. The operator guide covers policy selection and output cleanup on continuation.

## Separate work

The [roadmap](../../../plans/roadmap.html#k-value) keeps model usefulness distinct from mechanics. Calibrate a task with a known effective edit and held-out cases before any separately approved unaided run. Keep score tuning, hosted isolation and egress, other providers, live accounting, active cancellation, concurrency, long-history strategy, session resume and checkpointing out of this release. Recheck version-specific transport assumptions when the SDK pin changes.
