# What an SDK experiment must prove

**Implementation agreement for [#99](https://github.com/Rakurai/optimus/issues/99)** · [Story](../../docs/stories/sdk-only/story.md) · [Slice plan](plan.md)

The feature uses `feature/sdk-only/main` from [merged f7dcb8c](https://github.com/Rakurai/optimus/tree/f7dcb8c). [Documentation proposal #98](https://github.com/Rakurai/optimus/pull/98) is separate. These are target behaviors. The working plan is `plans/sdk-only/plan.md`. Retain it at `docs/stories/sdk-only/plan.md` on completion.

## 1. Who controls the experiment · R1, R5, R6

Use [application-directed feedback](plan.md#1-how-should-the-conversation-get-feedback) in the SDK conversation. Reassess visibility of filenames under the editor boundary below. Keep tool permissions narrow. Use one fresh Claude Agent SDK conversation per experiment with the goal, effective permissions, measured parent, allowed history and platform guidance. Resume from Git without a transcript. The model can edit, explain or stop. Optimus controls permission, Check, budgets, execution, evaluation, released feedback, persistence, automatic selection and continuation.

Preserve scoped file access, isolated settings, structured reply validation, turn and elapsed limits, error handling and a content-free turn audit identifying the endpoint and outcome. Distinguish a usable reply from stream completion. Verify connection failure, no result, late edits and cleanup failure through bounded offline cases. Keep command status separate from experiment outcome. For `clo optimize`, verify both text and machine-readable results against these cases.

| Command outcome | Exit | Meaning |
| --- | --- | --- |
| `completed` | 0 | A stop condition or explicit agent stop. A stop can occur without recording an experiment. |
| `aborted` | 0 | The run stopped short without a halt. Supply a typed reason. Readers must check status even when exit is zero. |
| Refused | 1 | A precondition failed before work. Report a corrective action. |
| Halted | 2 | Report a typed integrity, infrastructure, conversation or observer failure. Preserve earlier commits. |
| Interrupted | 130 | Operator interrupt. Preserve the run identity and continuation instructions. |

An interrupted SDK stream is a conversation failure. An operator interrupt is distinct. Neither a halt nor an interrupt consumes an abandonment slot. An abandoned experiment is a marker within the run, never a command status.

### What reaches the editing conversation

The editor may see only material approved for workflow planning and editing. The caller, its studio assistant, platform execution, evaluation, review and redaction can use full project content. Their trust does not extend to the editor. Optimus enforces one release decision for every route into that conversation, including the visible files and paths, goal, platform guidance, history, diagnostics, execution feedback and tool output. The platform supplies the approved data and files through an explicit contract. Keep platform-specific interpretation there. Never infer permission to disclose raw artifacts, resolved values or trusted caller inputs from permission to run or evaluate them.

Exercise genuine SDK Read, Glob, Grep and edit operations against a scripted gateway. Include attempted access to excluded paths, filenames, hidden files, sidecars, evaluator inputs and links, and inspect complete requests for withheld synthetic values. Verify that approved files remain usable, an allowed edit can be measured, and a resumed run cannot reintroduce withheld content via history. Treat the prior filename visibility exception as a documented limitation requiring a fresh decision if it persists. Do not expand tool authority or add a hosted tier or redaction service.

## 2. Platform contract · R1, R2

- Keep built-in discovery, explicit module and class, and installed `clo.platforms` entry points. Validate the selected adapter and its configuration schema before expensive work. Exercise platform-owned settings, including a plugin temperature.
- Call `prompt_fragment()` without a role. Prove the fragment reaches the opening. Remove `AgentRole`, the role argument, `ProposerCheckObjection` and aliases. Agree a Check value and the minimum context its consumer needs. A required-role override and an obsolete precheck silently inheriting an empty Check must fail clearly. Identify the adapter and corrective action. Allow intentionally empty hooks.
- Apply the same policy-narrowed manifest permissions to the tools and independent diff check. Reject out-of-scope changes, invalid syntax and deterministic platform violations before running the candidate. Include a manifest file excluded by policy. Every objection blocks, including low severity. Deliver the allowed objections together, counting one retry per response round. The cap counts Check retries after the initial Check and resets after each platform repair. Recheck each repair. Skip automatic platform execution for an unchanged candidate. Preserve explicit standalone evaluation and measurements of real edits that leave a score unchanged. Bound the total executions by one plus the repair allowance. Record actual counts. Retire role-specific setting names when agreeing the Check budget, with a field-specific execution diagnostic for obsolete spelling.
- Keep scaffold validation, runner, comparability, safe failure feedback, evaluation and standalone use. Establish the ordinary runtime environment required for each supported launcher. Supply only those entries and explicitly declared values scoped to each recipient. Preserve declared plugin inputs such as `COMFYUI_URL` and `COMFY_OPT_RUN_ID`. Reject conflicting declarations before launch. Never forward optimizer credentials. Inspect adapter configuration and both actual child environments for baseline, candidate, repair and standalone evaluation with positive and negative synthetic values. This limits inheritance. It cannot sandbox arbitrary local code.

## 3. What constitutes a measurement · R2, R5

Bind baseline and candidate to the exact inputs entering execution. Compare measured files after the runner, after evaluation and before commit, including after the lesson. Reject drift even if a platform read the original and returned a plausible score. Verify additions and deletions. Allow separate traces and evidence. Preserve one selected working policy snapshot for criteria, execution and the recorded baseline, including dirty tracked default and explicit policies. Never overwrite operator files.

Keep run and experiment identity across repairs. Give each actual execution a distinct attempt identity and isolated outputs, including retries after failures. Preserve earlier artifacts and link the final result to the exact attempt within the stable `clo/output/<run>/<experiment>` evidence directory. Keep the baseline under its own run directory entry. A rejected Check consumes no platform execution. A clone can retain the reference without the media.

Optimization requires comparable output and a finite numeric configured primary metric, including for the baseline. Zero is valid. Missing, malformed, nonfinite and failed evaluations have explicit, distinguishable reasons. No empty success, fabricated score or measured record may follow. Preserve available safe evidence. The following dispositions are proposed for review.

| Case | Bounded behavior |
| --- | --- |
| Baseline lacks a usable required metric | Return `aborted` with an explicit reason before opening a conversation. Do not advance the run or seed a comparison. |
| Candidate output the platform identifies as repairable | Release safe feedback. Retry within the repair allowance, then abandon once with the reason. |
| Missing or unusable candidate measurement without a repair action | Abandon once, count against the abandonment cap and keep the prior comparison point. |
| Broken evaluator process, integrity violation or unclassified infrastructure failure | Halt visibly without scoring or promoting the candidate. |

**Standalone evaluation has a different purpose.** A successful unjudged run with usable output may return exit zero, retained media and a reference with no score. It needs neither an analyst nor optimizer settings. Never infer a zero score or a measured experiment from that output. A broken runner or evaluator, including a failed child process, must return a nonzero failure with a clear reason. An empty metric map alone cannot establish which case occurred.

## 4. What a reader can trust · R4, R5

Write `measured` for a usable new experiment, including unchanged scores, regressions and constraint failures. Keep baseline identity distinct. A missing or invalid baseline cannot seed an experiment. Keep eligibility under explicit constraints separate from metric movement, objective direction, best selection and an operator's choice. Automatic comparison uses the latest eligible measurement or the measured baseline as fallback. Best selection respects feasibility, direction and baseline competition. Preserve the caller's explicit start revision and current continuation and apply policy rules.

Store the full immutable comparison commit ID, primary before and after, both complete metric vectors, constraints and eligibility, evidence reference, run and experiment, actual hypothesis and available lesson. Preserve chronological ancestry separately. Do not invent a proposer, plan, analysis, diagnosis, rationale or summary. Show the real diff. Omit absent narrative in Git, text and proposed JSON. Keep genuine existing narrative. No extra model call for a description.

**Decisive example.** Measure eligible A, then ineligible B, then C built from A. Give each a distinct edit and two distinct metrics. In a fresh clone, history still contains B. For C compare the stored ID, scalar, vectors, changed paths and exact hunks in text and JSON against A and the independent Git diff A → C. Continue from this history. Include a run with only baseline eligible. Confirm evidence can be located when present and reported unavailable when absent.

Read fixed historical samples independent of the new writer. Include known success with adequate evidence, prose metrics, missing parent or outcome in documented older formats, revise, safe old counts and reasons, and abandonment without a payload. Use a documented older success as a comparison only where its measurements and eligibility establish that use. Recover only supported facts. Mark unresolved comparisons unavailable. Explicit unknown outcomes remain inspectable and excluded from automatic parenting and best selection even with a high numeric score. Never rewrite history, require current configuration to read it, or write new success or revise experiments.

## 5. What leaves the loop · R5

After exhausted Check or repair, record one abandonment marker without candidate edits. Keep the actual stage, reason, comparison parent, relevant counts and permitted evidence. For a malformed response, report only known facts. Never infer a schema retry count or reconstruct a diagnosis to redact it.

Notify each listener once after commit with committed identity and released facts only. A failing observer leaves the commit readable. Seed private values into objections, rejected output and observer exceptions. Check the abandoned event **and the next event**, Git, CLI text and JSON, audit, progress and halt output. None may expose those values, raw or prior terminals, expired worktrees or hidden diagnostics. Exercise actual listeners and record bytes independently of construction guards.

## 6. What an author can configure and generate · R2, R3

For new and continuing optimization, reject obsolete `optimizer.deployment`, `optimizer.temperature`, `optimizer.log_llm_content`, `stop_conditions.transient_retry_cap` and `stop_conditions.schema_retry_cap` before work. Cover default and explicit policies. Name each key and remedy without echoing its value. Do not silently drop or translate it. Keep historical inspection, platform namespaces and unrelated keys outside this refusal.

Trace all controls to observable effects. Preserve real stop conditions, effective permissions, constraints, endpoint identity, model, credentials, turn bounds, policy capture, run identity, `from_rev` and between-iteration cancellation. Remove the single-role endpoint selector. Resolve the disputed controls in the plan before changing their contracts. A local endpoint declaration and traffic flags cannot enforce destination or request count.

Choose one supported plugin layout. Update `clo init`, `clo scaffold`, help, examples, scaffold validation and execution together. Provide migration instructions for existing evaluator-only users. Through the installed CLI, test both generated projects from relative and absolute paths and assert the exact template metric. Reject incomplete layouts and expose child failures. Keep standalone evaluation independently callable.

## 7. Proof of completion · R3, R4, R6

Update intent, architecture, glossary, adapter instructions, CLI help, examples, invoice policy, fixtures and active agent discovery together. Remove the graph workflow skill from discovery. Preserve historical research, superseded decisions and delivered plans. Route operative standards changes to their owner.

For each retained abstraction, setting, test and guard affected by this change, identify a current requirement or caller, the observable regression it catches, and whether a simpler direct SDK implementation would pass. Remove unsupported machinery across the full path, including renamed equivalents. Prefer observable behavior to call counts in source, annotations or mocked stage transitions. Preserve mandated ownership, release and import guards while independently testing released content.

The [producer release and later integration checks](plan.md#6-verify-the-installed-release) are separate. Require an independently verified Optimus release before resuming the consumer port. Report real consumer evidence separately. Do not claim interoperability from the reference platform alone.
