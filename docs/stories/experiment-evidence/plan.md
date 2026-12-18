# Retain unrecorded experiment evidence

[Story](story.md) · [Agreement](https://github.com/Rakurai/optimus/blob/1162330d39c172c340fd8ad21188e16c291b6c8f/plans/experiment-evidence/spec.md) · [Feature #178](https://github.com/Rakurai/optimus/issues/178)

## Retain and resume safely

[Slice #179](https://github.com/Rakurai/optimus/issues/179) covered criteria 1–3 together. Keeping output alone would have blocked a retry. The platform records an exclusive claim for each attempt. The next explicit execution can then use a distinct location. An occupied directory alone proves nothing.

[PR #187](https://github.com/Rakurai/optimus/pull/187) verified that infrastructure and integrity halts keep available output without a measurement. Tests check a failure after a repair, a second halt, eventual success, interrupted retries, orphan cleanup and foreign files.

## Verify the installed producer

[Verification #186](https://github.com/Rakurai/optimus/issues/186) covered criterion 4. A separately installed platform exercised the CLI in fresh processes. Only the successful attempt supplied the recorded experiment reference. Its earlier attempts remained available locally. Consumer verification follows the release.
