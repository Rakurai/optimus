# Finish the SDK experiment contract

**17 December 2026 · In progress** · [Story](../../docs/stories/sdk-only/story.md) · [Agreement](spec.md) · [#99](https://github.com/Rakurai/optimus/issues/99)

Use `feature/sdk-measurements/main` from the reconciled default branch after [#111](https://github.com/Rakurai/optimus/pull/111). The earlier adapter slices establish useful cases. Verify each against the simplified loop before counting it as delivered.

## 1. How should the conversation get feedback?

**[Spike #100](https://github.com/Rakurai/optimus/issues/100) · Accepted · Agreement §1**

Keep [directed feedback](../../docs/stories/sdk-only/story.md#feedback-decision). Preserve distinct failure handling for an interrupted stream and a candidate that changes after measurement. Test repairs with ignored trace files present.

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

**[#145](https://github.com/Rakurai/optimus/issues/145) · Verified at 536cf97 · Agreement §7**

**Optimus owns this gate.** Install the distribution in clean supported Python 3.12 and 3.13 environments. Verify executable, package origin, revision and resolved adapter class with a stale-install negative control. Exercise the built-in path, explicit class and installed entry point. Run the realistic offline reference and current-format cases through the CLI, including scaffold checks, standalone evaluation, a repaired SDK experiment, fresh clone and restart. With the installed reference platform, run standalone evaluation without an analyst or optimizer settings. Confirm success with unjudged media, an accessible file and no score. Break the evaluator and require a nonzero error. Give optimization the same unscored output with a required objective and verify it cannot become a measurement. No sibling checkout, new consumer pin, live service or external model is needed.

Recheck the [workflow](../../docs/agents/workflow.md) and current authorization at each boundary for affected checks, full offline validation and merge authority. Require green checks, independent whole-feature review on current base and head covering R1–R6, no unresolved deviations and engineer review of intent and cross-project contract changes. Publish the release only after approval. Verify that its adapter contract matches the reviewed feature revision or record the coordinated changes.

**Consumer merge follows release.** The consumer owner installs and verifies the exact released revision and actual adapter in isolation, rejects a stale install and repeats standalone evaluation and a bounded SDK experiment with offline platform substitution on an imported target. Require a real objection, corrected file, distinct attempts and measured commit. Have the GUI read that same repository, including the A → C comparison, run, baseline, constraints, output location, missing media and bounded abandonment diagnostics. Compare against Git and CLI. Record this part of R4 separately before calling the port complete.

## 7. Skip an unchanged repair

**[#146](https://github.com/Rakurai/optimus/issues/146) · In progress · Agreement §§2–5, 7**

Whole-feature review found that a repair turn could repeat a failed execution without changing the candidate. Verify the repair limit and the actual outputs when a correction finally changes the files. Clarify policy selection and output cleanup on continuation. Repeat the installed release checks and independent review after integration.

## Separate work

The [roadmap](../roadmap.html#k-value) keeps model usefulness distinct from mechanics. Calibrate a task with a known effective edit and held-out cases before any separately approved unaided run. Keep score tuning, hosted isolation and egress, other providers, live accounting, active cancellation, concurrency, long-history strategy, session resume and checkpointing out of this release. Recheck version-specific transport assumptions when the SDK pin changes.
