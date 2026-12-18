# Keep the evidence of a halted experiment

**Approved implementation agreement** · [Story](../../docs/stories/experiment-evidence/story.md) · [Plan](plan.md)

This correction starts from a3c58f7. It extends the baseline protection in #172 to an experiment after a recorded baseline. It gates the installed check for [comfy-opt #135](https://github.com/Rakurai/comfy-opt/pull/135).

## Acceptance

1. **Preserve output.** When a platform failure (including evaluator failure) or a change to the measured surface halts an unrecorded experiment, preserve available output across its attempts, including partial files and prior repairs. An operator can locate them from run and experiment after temporary checkout removal. Keep bytes, digests and relative paths intact. Keep diagnostics and machine paths local.
2. **Halt accurately.** Keep the existing exit 2 and infrastructure or integrity reason. No measurement, abandonment, consumed iteration, best change, parent change or automatic resubmission. Reading history does no work. Keep prior recorded evidence and baseline intact.
3. **Resume safely.** Explicit resume can finish the same experiment under the same run. Use distinct attempt identities without overwriting or renumbering retained attempts. Preserve repair limits, seed behavior and comparison rules. A subsequent measurement references its actual successful evidence. Protect earlier evidence through another failure, interrupted retry and orphan cleanup. A foreign leaf cannot authorize reuse, deletion or bypass.
4. **Verify offline.** Exercise real Git and scripted SDK edits. Verify the installed producer with an offline external adapter for scoring failure, surface drift and successful resume. The consumer checks the released producer separately.

No general crash recovery, new history format, automatic retry, altered scoring, platform-specific logic or live service.
