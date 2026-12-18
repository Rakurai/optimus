# Keep experiment output on halt

[Story](../../docs/stories/experiment-evidence/story.md) · [Agreement](spec.md) · [Feature #178](https://github.com/Rakurai/optimus/issues/178)

## 1. Resume without losing output

Cover criteria 1–3 together. Retaining files alone would make the next attempt collide with them. Use real Git, scripted edits and platform failures. Check the original files again after recovery and verify the measurement points to the successful attempt. Include foreign leaves and interrupted retries.

## 2. Verify installed behavior

Cover criterion 4 after the first slice. Use a separately installed offline adapter and fresh processes. Demonstrate both failure paths and recovery, then confirm no unrelated change to prior evidence or history. The installed consumer check follows release.
