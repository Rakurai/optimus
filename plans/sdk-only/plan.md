# Finish the SDK experiment contract

**17 December 2026 · Proposed** · [Story](../../docs/stories/sdk-only/story.md) · [Agreement](spec.md) · [#99](https://github.com/Rakurai/optimus/issues/99)

Feature branch `feature/sdk-only/main` starts at merged f7dcb8c. Only the offline comparison is active. No implementation slice or interface decision is authorized. Keep the public changes in one coordinated release. The sections below identify the evidence needed before each decision.

## 1. How should the conversation get feedback?

**Spike · In progress · Agreement §1**

The current driver directs four kinds of turn. The pinned SDK 0.1.48 exposes generic `@tool` and `create_sdk_mcp_server` facilities. Neither establishes a safe evaluation protocol. Before freezing any interfaces, compare directed feedback with an Optimus-owned in-process tool that the model can request. Exclude plugin-provided servers and hooks. Keep the same permissions and authority in both cases.

Use one small offline workload, the bundled CLI, a scripted gateway and the same realistic adapter. Set numerical bounds on elapsed time including runner time, model requests, platform executions and repairs before running. Enforce the request bound at the gateway. Include an objection followed by correction, a failed execution followed by repair, missing and duplicate requests, a post-evaluation edit, a stop, a failed stream and a timeout.

Compare actual platform calls, model requests, released information, committed tree, lesson attribution, visible stop or failure, and production and test code each approach needs end to end. Record which usage, turns and costs the gateway actually reports. A deadline or optional cost field cannot guarantee a request ceiling. Choose the tool only if it removes overall complexity while preserving every guarantee. Otherwise retain directed feedback. Record the findings, costs and decision with the story. Settle adapter imports, reply structure, optional JSON fields and event subscribers with their owners **after** this comparison. Do not keep both paths.

## 2. Prove what reaches the platform

**Tentative · Depends on 1 · Agreement §§2–3**

Today independent Check admits files the policy excludes. Adapter configuration can be empty while subprocesses still inherit credentials. Check attempts do not distinguish actual executions, and repairs can reuse the same output path.

Take one installed reference adapter through discovery, guidance, rejection, correction, runner failure, repair and evaluation. Use a real file-backed workload sensitive to the allowed edit, two metrics, explicit constraints, traces and separate output artifacts. Count actual invocations. Verify policy narrowing, intentionally empty hooks and obsolete integrations, caps, safe environments and distinct execution outputs. Bind each execution to its pre-run files. Challenge the runner and evaluator separately with mutations. A changed file during the lesson must also prevent a measured commit.

## 3. Follow one measurement into Git and back

**Tentative · Depends on 2 · Agreement §§3–4**

The current loop can build a result with no primary score. The record builder can mix the comparison score with baseline metrics, and the CLI diffs the chronological predecessor. Follow a valid zero and each unusable result through the agreed dispositions. Distinguish a valid unjudged output from a failed invocation and from an optimization missing its required primary. Verify the clone example and frozen historical fixtures. Confirm explicit unknown outcomes cannot win. Compare a continuation and apply under opposing objectives to detect an accidental selection policy change.

Remove the conversions from `iteration.py` through `run_loop.py`, Git, history and `clo show` that currently manufacture explanations or require obsolete outcome types. Verify an actual hypothesis and lesson survive, the change comes from Git and no extra author is needed. Exercise real CLI output in both formats.

## 4. Prove failure and observation are safe

**Tentative · Depends on 3 · Agreement §§1, 5**

An event can still carry the raw terminal and the next one can retain it. Verify both events following exhausted Check and repair, plus historical redaction and an observer throwing a private message. Assert persistence order and inspect the actual bytes released. Exercise failed connection, missing result, disconnect after a reply and scratch cleanup errors. Verify completed and aborted results separately at exit zero, refusal at 1, typed halt at 2 and operator interruption at 130. Tree mismatch currently aborts at zero. Require an integrity halt. Keep committed work readable.

## 5. Make the supported route the one users get

**Tentative · Depends on 2–4 · Agreement §§2, 6–7**

Both generators currently emit only an evaluator despite help describing two scripts. Relative paths can yield an empty result where an absolute path gives accuracy 0.5. Correct both generators and prove the exact expected score in each path form. Current templates specify accuracy 0.5 for scaffold and 0.0 for init. The latter must remain distinguishable from failure. Retire implicit layout switching and private handoffs once the supported path and migration are agreed. Check the invoice example, policy refusals and discovery from a clean project. Update all active instructions in this release.

Throughout steps 2–5 collect a compact list of current consumers, retained protections, removed machinery and the concrete defect each replacement check catches. Revisit driver source scans and former role fixtures. Independently review the list against a direct SDK implementation before release.

## 6. Verify the installed release

**Tentative · Depends on 1–5 · Agreement §7**

**Optimus owns this gate.** Install the distribution in clean supported Python 3.12 and 3.13 environments. Verify executable, package origin, revision and resolved adapter class with a stale-install negative control. Exercise the built-in path, explicit class and installed entry point. Run the realistic offline reference and frozen historical cases through the CLI, including scaffold checks, standalone evaluation, a repaired SDK experiment, fresh clone and restart. With the installed reference platform, run standalone evaluation without an analyst or optimizer settings. Confirm success with unjudged media, an accessible file and no score. Break the evaluator and require a nonzero error. Give optimization the same unscored output with a required objective and verify it cannot become a measurement. No sibling checkout, new consumer pin, live service or external model is needed.

Recheck the [workflow](../../docs/agents/workflow.md) and current authorization at each boundary for affected checks, full offline validation and merge authority. Require green checks, independent whole-feature review on current base and head covering R1–R6, no unresolved deviations and engineer review of intent and cross-project contract changes. Publish the verified revision and contract together only after approval. Until then the adapter port stays paused and GUI work stays independent.

**Consumer integration follows release.** The consumer owner installs and verifies the exact released revision and actual adapter in isolation, rejects a stale install and repeats standalone evaluation and a bounded SDK experiment with offline platform substitution on an imported target. Require a real objection, corrected file, distinct attempts and measured commit. Have the GUI read that same repository, including the A → C comparison, run, baseline, constraints, output location, missing media and bounded abandonment diagnostics. Compare against Git and CLI. Record this part of R4 separately before calling the port complete.

## Decisions to settle before the affected steps

- **Before 2** agree minimum child runtime entries and the credential collision rule with the adapter owner. Confirm the proposed Check cap unit and what to do with an unchanged candidate. Today an empty diff bypasses platform Check and can still score. Prefer avoiding duplicate execution unless remeasurement is intentional. Keep an unchanged score from a real edit.
- **Before 3** confirm the bounded optimization failure dispositions in §3. Separate malformed or missing evidence from an older record whose facts are recoverable.
- **Before 4** decide whether a good reply followed by disconnect can be used. Prefer halting before commit when integrity cannot be established. Make cleanup failure visible without leaking paths.
- **Before 5** agree one layout with platform authors. Prefer explicit runner and evaluator scripts for the built-in path if this removes the hidden protocol. Preserve the independent command. Trace `secrets.provider`, `secrets.redact_in_logs` and discarded top-level `constraints` through consumers. Refuse ineffective execution settings by name after confirming ownership. Avoid blanket unknown-key rejection.
- **Before 5** obtain owner dispositions for ignored `RunConfig.intent`, `parent_ref`, reserved reasons and namespaces, selection hooks and the injectable goal evaluator. Remove unused arguments and speculative runtime hooks, keeping observed goal and stop behavior. Verify independent Azure plugin use before changing settings. Do not restore older workflows.

## Separate work

The [roadmap](../roadmap.html#k-value) keeps model usefulness distinct from mechanics. Calibrate a task with a known effective edit and held-out cases before any separately approved unaided run. Keep score tuning, hosted isolation and egress, other providers, live accounting, active cancellation, concurrency, long-history strategy, session resume and checkpointing out of this release. Recheck version-specific transport assumptions when the SDK pin changes.
