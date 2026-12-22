# Future Work

Deferred capabilities within Optimus's scope. Items are not committed to a timeline and are input to roadmap planning. [The PRD](PRD.md) owns scope. Cross-project exploration and the broader scientific workflow are outside Optimus and described in [the discussion notes](discussions/VISION.md).

## History compaction

Optimization branches and merged tries accumulate. Future work: pruning of abandoned exploration paths.

## Staleness detection

Detect when recorded measurements may be invalid:

- Track the plugin, rubric and dataset versions behind each measurement.
- Flag tries whose measurement context changed since they ran.
- Recommend re-measurement for stale tries.

## `clo package` command

Packaging an artifact after optimization:

- Bundle the optimized files for deployment.
- Include benchmark summary and optimization metadata.
- Exclude traces and run output by default.

## Evaluator utilities

- A `per_field` breakdown convention for structured-output measurements, so an evaluator can say which fields fail.
- A shared module with `flatten_json` (dot-notation flattening with array index alignment and case-insensitive matching) and `field_level_f1`, lowering the bar for structured-output measurements.

## Per-role model selection

Use a different model for each role. The roles share one runtime and one trust domain today, and the same model may serve all three.

## Lean mode

A policy toggle that stops the builder reading surface contents and forces it to work from the prescription and failure details. Trades generality for a smaller token budget.
