# Keep evidence when a baseline halts

**Approved implementation agreement** · [Story](../../docs/stories/baseline-evidence/story.md) · [Plan](plan.md)

Branch `feature/baseline-evidence/main` starts at `1a11df3900ca884fd7b82e03df2be272785089a5`. The [roadmap](../roadmap.html#s-baseline-evidence) and [consumer report](https://github.com/Rakurai/comfy-opt/issues/126#issuecomment-7844929738) identify the release dependency.

## Acceptance

1. **Retain evidence.** During a new optimization baseline, preserve available local output when the runner or evaluator reports infrastructure failure after claiming its output, or the measured surface changes. Include partial output. After checkout removal and reopening, the operator can locate the attempt from the run and distinguish it from any later attempt. Preserve artifact bytes, relative relationships and supplied digests. Keep raw diagnostics, credentials and machine paths out of shared history and model feedback.
2. **Halt without a measurement.** Preserve exit 2 and the applicable infrastructure or integrity reason in text and JSON. Record no baseline measurement, branch, best score, comparison or abandonment. Start no editing conversation. If there is no output, invent none.
3. **Retry safely.** Recovery alone never executes. After fixing the cause, an operator can explicitly repeat the new-run command with the same run ID and selected inputs. Give each execution a distinct identity without replacing or renumbering earlier attempts. Demonstrate two failures followed by success. Only the successful measurement seeds the run and its evidence reference resolves exactly. Preserve the original attempts even if a later retry is interrupted. Never resubmit automatically on ambiguous acknowledgment.
4. **Respect ownership.** Preserve the platform's exclusive output claim. A conflicting claim still refuses with `OUTPUT_CLAIMED` before using the occupied leaf. The existence or name of a directory does not establish ownership. Never skip around, move or delete foreign output. Preserve siblings, standalone media and recorded evidence on restart.
5. **Verify the installed boundary.** Use real Git and a separately installed reference adapter offline. Exercise the two halt categories, retry, collision and successful reopening. Check exact artifact bytes and Git refs before and after. Document supported recovery and its limits in the operator and adapter guidance. Recheck the installed consumer against the released producer before consumer release.

## Scope

Optimus controls attempt assignment, recovery and measurement history. The platform owns its output and supplies the evidence. Keep the released adapter call signatures, seed semantics and recorded reference resolution. Design chooses the smallest safe allocation and storage scheme. Do not infer a measurement from retained files.

Preserve current behavior for a baseline lacking a required metric, standalone evaluation, repairs and abandonment. Preserve separate interruption cleanup except where it would remove evidence retained under this agreement. No new scheduler, general submission reconciliation protocol, history migration, search policy change, live trial or consumer edits.
