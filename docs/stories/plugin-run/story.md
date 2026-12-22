# Run a plugin and observe an artifact

## Outcome

An operator or caller can execute and observe a project's artifact, at the current tree or any revision, through a domain plugin that implements the published plugin interface. `clo run` returns the samples, outputs, observations and declared summaries with local evidence references. It creates no branch or commit. A plugin author can port to the interface and see it work end to end.

## Behavior

The feature implements the plugin interface in [the plugin contract](../../plugin-contract.md) and O4 of [the PRD](../../PRD.md), spelled by [the caller contract](../../caller-contract.md). The plugin interface types are already merged (`clo.models.plugin`).

1. **Plugin loading.** The project names its plugin, and Optimus loads it and calls `describe` before any other hook. A request is validated against the description before work starts (C1).
2. **`clo run [--at <revision>] [--count <n>] [--combine <batch_id>…] --request <path>`.** Executes the current artifact or the named revision, then calls `observe` and, for questions that need it, `analyze`. The result carries `at`, `execution_id`, `batch_id`, `counts`, `outputs`, `observations`, `summaries`, `combined` and `warnings` (O4, C4).
3. **A revision from another checkout.** `--at` materializes the revision's artifact, inputs and rubric for the plugin without reading or changing the operator's checkout (O4, G3).
4. **Sampling and reuse.** `--count` requests samples. A continuing sample index and earlier answers for identical outputs reach the plugin as the contract spells. The result reconciles requested and actual counts (C4, N3).
5. **Rubric and summaries.** The branch rubric supplies the questions. Optimus computes only the declared summaries from stored answers (M1, M2). An empty rubric still produces output records.
6. **Evidence and batches.** Evidence stays outside Git under a per-attempt location that a repeat run cannot overwrite (G2). Batches persist locally per revision. The combined view is computed on read and never changes recorded evidence (C4).
7. **Failure and safety.** A candidate failure and an infrastructure failure stay distinct (F1). The run is a G3 writer: it refuses with `RUN_IN_PROGRESS` while another writer owns the project, and `clo status` reports it with kind `run`. Progress goes to the event file.
8. **Cutover.** `clo run` replaces `clo evaluate`. This feature removes `clo evaluate` and the adapter path it uses, with no dual support.
9. **Contract gaps.** The key names that the types guessed (plugin identity, input and environment entries, the execution request without its environment, `configuration` and `execution_controls` shapes) are spelled in the plugin contract and fixtures, with consumer review.

## Acceptance criteria

- A fake plugin that implements `DomainPlugin` runs through `clo run` for the current tree and for `--at` a prior revision, with the operator's checkout untouched and no commit created.
- Every applicable fixture in `docs/fixtures/` round-trips through the implemented types.
- The M2 example (values 0, 4 and unavailable; median and fraction above zero) gives 2 and 1/2 with coverage 2/3. Missing, false, zero and empty answers stay distinct.
- A repeated run, a repair and a resample never overwrite earlier evidence.
- A run refused for `RUN_IN_PROGRESS`, a missing revision or an unsafe checkout reports a distinct reason, per the caller contract's error codes.
- An infrastructure failure never reads as a candidate failure.
- `clo evaluate` no longer exists, and `docs/architecture.md` reflects the new command and its gap rows.
- Tests use a fake plugin and make no LLM calls.

## Scope boundaries

- No change, optimize, continue, apply or integrate behavior, and no role conversation.
- No init, scaffold or scaffold-check decision (PRD Q2) and no reference plugin (a later feature).
- No edit to a consumer repository.
- Full history and show reads beyond the batches view stay with the directed-change feature.

## Open questions

None blocking. How the project names its plugin, and where batches and evidence live on disk, are settled in slice design within the contract's constraints.
