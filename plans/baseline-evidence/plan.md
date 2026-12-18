# Baseline evidence delivery

**In progress** · [Story](../../docs/stories/baseline-evidence/story.md) · [Agreement](spec.md) · Base `1a11df3`

### 1. Reopen a halted baseline and retry safely

Authorized. Cover criteria 1–4 together. Retaining files alone would block a same-ID retry under the current fixed leaf. Reproduce the lost output with a failing evaluator and surface drift. Check an early failure, collision and interrupted retry. Preserve prior bytes and prove only a successful baseline enters history. Update the recovery contract alongside the behavior.

### 2. Verify the installed result

After the first slice, satisfy criterion 5 using a clean CLI installation and external adapter. Reject a stale package, verify output after checkout removal and compare the successful evidence reference against Git. Return the reviewed producer revision for the consumer check. Consumer verification uses the released revision and gates [comfy-opt #135](https://github.com/Rakurai/comfy-opt/issues/135), without requiring a consumer change to verify the producer.

Retain this plan beside the story in `docs/stories/baseline-evidence/` at completion.
