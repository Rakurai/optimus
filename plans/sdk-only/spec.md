# What an SDK experiment must prove

**Implementation agreement for [#99](https://github.com/Rakurai/optimus/issues/99)** · [Story](../../docs/stories/sdk-only/story.md) · [Slice plan](plan.md)

These are targets for the current project format. Leave older projects, histories and operator files untouched. No backward-compatibility layer or migration is required.

## 1. Who controls the experiment · R1, R5, R6

Use [application-directed feedback](plan.md#1-how-should-the-conversation-get-feedback) in the SDK conversation. Keep [ADR 0013](../../docs/adr/0013-one-conversation-per-iteration.md) permissions and the [accepted filename limitation](../../docs/stories/sdk-native-loop/plan.md). The editor can read the worktree. Any narrower requests about what to read are cooperative. Enforce the effective edit surface through SDK permissions and the independent diff Check. Use one fresh Claude Agent SDK conversation per experiment with the goal, effective permissions, measured parent, allowed history and platform guidance. Resume from Git without a transcript. The model can edit, explain or stop. Optimus controls permission, Check, budgets, execution, evaluation, released feedback, persistence, automatic selection and continuation.

Preserve scoped file access, isolated settings, structured reply validation, turn and elapsed limits, error handling and a content-free turn audit identifying the endpoint and outcome. Distinguish a usable reply from stream completion. Verify connection failure, no result, late edits and cleanup failure through bounded offline cases. Keep command status separate from experiment outcome. For `clo optimize`, verify both text and machine-readable results against these cases.

| Command outcome | Exit | Meaning |
| --- | --- | --- |
| `completed` | 0 | A stop condition or explicit agent stop. A stop can occur without recording an experiment. |
| `aborted` | 0 | The run stopped short without a halt. Supply a typed reason. Readers must check status even when exit is zero. |
| Refused | 1 | A precondition failed before work. Report a corrective action. |
| Halted | 2 | Report a typed integrity, infrastructure, or conversation failure. Preserve earlier commits. |
| Interrupted | 130 | Operator interrupt. Preserve the run identity and continuation instructions. |

An interrupted SDK stream is a conversation failure. An operator interrupt is distinct. Neither a halt nor an interrupt consumes an abandonment slot. An abandoned experiment is a marker within the run, never a command status.

## 2. Platform contract · R1, R2

- Exercise built-in, explicit class and installed `clo.platforms` discovery. Use a typed platform contract and validate the selected configuration before expensive work. Keep platform settings in their own namespace. Verify the actual installed hooks. Avoid a parallel signature registry or detection of retired interfaces.
- Deliver one role-free `prompt_fragment()` and send the current diff and useful context to Check. An empty fragment or no objections is valid. Use domain terms for objections and retry limits throughout.
- Enforce the same effective surface in SDK permissions and independent Check. Reject a policy-excluded file, invalid syntax and deterministic platform objections before candidate execution. Any objection blocks. Send permitted feedback together. Count retries after initial Check, once per objection round. Reset after platform repair and check each repair. A tool denial alone consumes no Check retry. Skip unchanged candidates. A real edit with an unchanged score remains a measurement.
- Validate declaration structure without resolving credentials. An explicit scaffold probe may need a declared endpoint and installed model inventory. A runner can need that endpoint and a standalone run ID. Only the evaluator can need an analyst key. Exercise `COMFYUI_URL`, `COMFY_OPT_RUN_ID` and a configured analyst variable accordingly. Preserve explicit platform settings. Reject conflicting declarations before launch. Supply children only ordinary runtime necessities and their declared values. Never pass optimizer credentials. Verify actual subprocess environments. In-process plugins are trusted local code.

## 3. What constitutes a measurement · R2, R5

Bind baseline and candidate to the exact inputs entering execution. Keep the pre-run surface as the reference for the measured tree. Reject drift from runner, evaluator or lesson at the commit boundary without repeating equivalent comparisons. Preserve Git compare-and-swap. Verify additions and deletions. Allow separate traces and evidence. Preserve one selected working policy snapshot for criteria, execution and the recorded baseline, including dirty tracked default and explicit policies. Never overwrite operator files.

Distinguish the original project root from the execution checkout. Keep recorded output available after the checkout is removed. Keep run and experiment identity across repairs. Give each actual execution a distinct attempt identity and isolated outputs, including retries after failures. Preserve earlier artifacts and link the final result to the exact attempt within the stable `clo/output/<run>/<experiment>` evidence directory. Keep the baseline under its own run directory entry. Keep seed identity stable across repairs. A rejected Check consumes no platform execution. The plugin owns each fresh output leaf. Refuse duplicate claims without deleting other attempts or standalone media. Preserve recorded evidence on restart. Unrecorded interrupted work may be discarded. A clone can retain the reference without the media.

Optimization requires comparable output and a finite numeric configured primary metric, including for the baseline. Zero is valid. Missing, malformed, nonfinite and failed evaluations have explicit, distinguishable reasons. No empty success, fabricated score or measured record may follow. Preserve available safe evidence. Use these dispositions.

| Case | Bounded behavior |
| --- | --- |
| Baseline lacks a usable required metric | Return `aborted` with an explicit reason before opening a conversation. Do not advance the run or seed a comparison. |
| Candidate output the platform identifies as repairable | Release safe feedback. Retry within the repair allowance, then abandon once with the reason. |
| Missing or unusable candidate measurement without a repair action | Abandon once, count against the abandonment cap and keep the prior comparison point. |
| Broken evaluator process, integrity violation or unclassified infrastructure failure | Halt visibly without scoring or promoting the candidate. |

**Standalone evaluation has a different purpose.** A successful unjudged run with usable output may return exit zero, retained media and a reference with no score. It needs neither an analyst nor optimizer settings. Never infer a zero score or a measured experiment from that output. A broken runner or evaluator, including a failed child process, must return a nonzero failure with a clear reason. An empty metric map alone cannot establish which case occurred.

## 4. What a reader can trust · R4, R5

Write `measured` for a usable new experiment, including unchanged scores, regressions and constraint failures. Keep baseline identity distinct. A missing or invalid baseline cannot seed an experiment. Keep eligibility under explicit constraints separate from metric movement, objective direction, best selection and an operator's choice. Automatic comparison uses the latest eligible measurement or the measured baseline as fallback. Best selection respects feasibility, direction and baseline competition. Preserve the caller's explicit start revision and current continuation and apply policy rules.

Expose run listing and baseline through the CLI in text and JSON. Store actual repair counts, full immutable comparison commit ID, primary before and after, both complete metric vectors, constraints and eligibility, evidence reference, run and experiment, actual hypothesis and available lesson. Preserve chronological ancestry separately. Do not invent a proposer, plan, analysis, diagnosis, rationale or summary. Show the real diff. Omit absent narrative in Git, text and proposed JSON. Keep genuine existing narrative. No extra model call for a description.

**Decisive example.** Measure eligible A, then ineligible B, then C built from A. Give each a distinct edit and two distinct metrics. In a fresh clone, history still contains B. For C compare the stored ID, scalar, vectors, changed paths and exact hunks in text and JSON against A and the independent Git diff A → C. Continue from this history. Include a run with only baseline eligible. Confirm evidence can be located when present and reported unavailable when absent.

Exercise a partial current run and missing evidence. Treat an unknown outcome as unavailable for automatic comparison or selection. Do not infer absent facts from prose or invent a parent. Never rewrite an existing history.

## 5. What leaves the loop · R5

After exhausted Check or repair, record one abandonment marker without candidate edits. Keep the stage, reason, comparison parent, actual counts and usable evidence. For malformed responses report only known facts. Distinguish this case from a halt or an operator interruption.

Check actual feedback, Git, CLI text and JSON, progress, audit and errors for accidentally exposed credentials or raw diagnostics. Keep the existing release boundary. No listener framework, new read controls or extra model call.

## 6. What an author can configure and generate · R2, R3

Keep controls with observable effects. Verify stop conditions, effective permissions, constraints, model, credentials, endpoint identity, turn bounds, selected policy, run identity and explicit starting revision. Describe current settings directly. Do not build a catalogue of retired keys. Local endpoint settings and traffic flags cannot enforce destination or request count.

Verify the single built-in runner and evaluator layout through the installed CLI. Check generated projects, relative and absolute paths, real template scores including zero, invalid layouts and child failures. Keep standalone evaluation independently callable.

## 7. Proof of completion · R3, R4, R6

Reconcile active guidance, examples, CLI help and fixtures with the supported interface. Route operative standards changes to their owner.

For each retained abstraction, setting, test and guard affected by this change, identify a current requirement or caller, the observable regression it catches, and whether a simpler direct SDK implementation would pass. Remove unsupported machinery across the full path, including renamed equivalents. Prefer observable behavior to call counts in source, annotations or mocked stage transitions. Preserve mandated ownership, release and import guards while independently testing released content.

The [producer release and later integration checks](plan.md#6-verify-the-installed-release) are separate. Allow parallel consumer development on the exact [reviewed adapter revision](plan.md#freeze-the-adapter-interface-for-parallel-development) after installed verification. Require an independently verified Optimus release before merging that port. Report real consumer evidence separately. Do not claim interoperability from the reference platform alone.
