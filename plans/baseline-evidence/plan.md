# Baseline evidence delivery

[Story](../../docs/stories/baseline-evidence/story.md) · [Agreement](spec.md) · [Feature #160](https://github.com/Rakurai/optimus/issues/160)

## 1. Reopen a halted baseline and retry safely

[Slice #161](https://github.com/Rakurai/optimus/issues/161) covered criteria 1–4 together. Retention alone would have blocked the next attempt. The platform now records a successful exclusive claim before it executes. An explicit retry uses the next attempt without changing earlier files. Neither a directory nor a leftover checkout proves ownership.

[PR #165](https://github.com/Rakurai/optimus/pull/165) verified retention across evaluator failure, surface changes and interrupted retries. The tests check collisions and exact evidence on the successful baseline. An unusable primary still requires a new run ID.

## 2. Verify the installed result

[Verification #166](https://github.com/Rakurai/optimus/issues/166) covers criterion 5. Check a clean CLI installation and a separate reference adapter against the feature revision. Verify output after checkout removal and compare the successful evidence reference against Git.

The installed consumer check uses the released producer and gates [comfy-opt #135](https://github.com/Rakurai/comfy-opt/pull/135).
