# Baseline evidence delivery

[Story](story.md) · [Agreement](https://github.com/Rakurai/optimus/blob/cb850841a91429db215d9f046e3830bf12357ebb/plans/baseline-evidence/spec.md) · [Feature #160](https://github.com/Rakurai/optimus/issues/160)

## 1. Reopen a halted baseline and retry safely

[Slice #161](https://github.com/Rakurai/optimus/issues/161) covered criteria 1–4 together. Retention alone would have blocked the next attempt. The platform records a successful exclusive claim before it executes. An explicit retry uses the next attempt without changing earlier files. Neither a directory nor a leftover checkout proves ownership.

[PR #165](https://github.com/Rakurai/optimus/pull/165) verified retention across evaluator failure, surface changes and interrupted retries. The tests check collisions and exact evidence on the successful baseline. An unusable primary still requires a new run ID.

## 2. Verify the installed result

[Verification #166](https://github.com/Rakurai/optimus/issues/166) covered criterion 5. It exposed a real interrupt that left a measured baseline in Git despite exit 130. [PR #171](https://github.com/Rakurai/optimus/pull/171) corrected the discrepancy before recording. A synchronous platform call can still take time to return.

An installed CLI and a separately installed offline adapter confirmed that earlier bytes survive, the successful reference resolves after checkout removal, and opening a result submits nothing. A clone keeps the Git reference. The files remain local.

The installed consumer check uses the released producer and gates [comfy-opt #135](https://github.com/Rakurai/comfy-opt/pull/135).
