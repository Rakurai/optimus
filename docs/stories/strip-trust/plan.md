# Slice plan: remove obsolete trust machinery

Story: [story.md](story.md). Feature branch: `feature/strip-trust/main`. The implementation specification was retired with the feature. Read it with `git show 40f518b:plans/strip-trust/spec.md`.

All slices merged into the feature branch. Slice 6 is the corrective slice from the whole-feature review. Slice 7 is the corrective slice the engineer required on the feature PR.

| # | Slice | State | Observable outcome |
| --- | --- | --- | --- |
| 1 | Remove the record format version (OPT-6, OPT-30) | Merged (#354, PR #356) | Records are written and read with no version trailer or field. Show and history output carry no `schema_version`. |
| 2 | Report real causes (OPT-1, with its leak assertions) | Merged (#357, PR #359) | A failing runner, evaluator or SDK call shows its bounded message and stderr, the optimizer credential masked before truncation. |
| 3 | Complete records (OPT-7, OPT-2, OPT-4) | Merged (#360, PR #365) | The committed record holds the full request, evaluator feedback and the real abandon cause. The release seam is a plain function. The audit prohibition is gone. |
| 4 | One required-names list (OPT-3) | Merged (#366, PR #369) | A missing required name is refused once. The per-recipient machinery is gone. The `comfy-opt` break is reported to the coordinator first. |
| 5 | Edit-only path rules (OPT-5) | Merged (#370, PR #372) | Reads are unscoped. Edits through a link out of the surface are refused. |
| 6 | Mask the credential before every cut (corrective, from the whole-feature review) | Merged (#373, PR #375) | No prefix of the optimizer credential survives a cut in any failure text, committed `Cause:` or standalone evaluate. |
| 7 | Inherit the environment and drop the start check (corrective, required by the engineer on the feature PR) | Merged (#377, PR #379) | Children inherit the environment, and `clo start` checks only declaration syntax. |
