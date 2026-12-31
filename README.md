# Optimus

Optimus runs a bounded sequence of experiments in a Loam project. It reports what changed, which evidence supports each conclusion and why the search ended. The operator chooses what to adopt. Trellis is optional.

## Set up the standalone CLI

Use a POSIX environment with `uv`, Python 3.12 or 3.13 and a sibling [Loam checkout](../loam/README.md). Run these commands from this checkout.

```sh
uv sync --dev
make check-fast
```

## Inspect an existing project offline

Replace `/work/example` with the absolute directory of an existing Loam project. These commands require neither a running Loam service nor a model.

```sh
echo '{"project":"/work/example"}' | uv run clo list
```

Use an ID from the list in place of `composition`, the ID in the [example report](docs/contracts/examples/report.json).

```sh
echo '{"project":"/work/example","id":"composition"}' | uv run clo read
```

Inspect `tries` for interventions, lessons and dated assessments. Check `attainment` for the first successful try and `last_assessment` for the most recent conclusion. They can differ after reassessment. Keep the project’s `.optimus/` directory private. Reports and transcripts can contain prompts, file references and images.

## Run and stop a search

A new exploration requires the local [Loam service](../loam/docs/contracts/loam-service.md), its project adapter and a reasoning model. Use `LOAM_URL` for the service address. For standalone reasoning set `CLO_MODEL` to the served model name and `ANTHROPIC_BASE_URL` to its local Anthropic-compatible endpoint. `CLO_MODEL_TURNS` sets the turn budget per reasoning attempt. If a reasoning request fails or returns an unusable result, Optimus retries once with the same local model. Both attempts count toward the exploration deadline.

Use the mandate’s `seconds` to bound elapsed time, including waiting. A turn limit alone cannot end a stalled local request. If you omit the deadline, you may need to stop the exploration manually.

Use [Contract 4](docs/contracts/optimus-caller.md) to prepare the JSON request. Send the same project JSON as for `list` to `uv run clo describe` for supported limits. Pipe the request to `uv run clo start` and retain the returned ID. Work continues after the terminal closes. Send the project and ID to `uv run clo stop` to request cancellation. To check active work, pipe the same project JSON as for `list` to `uv run clo activity`.

```sh
echo '{"project":"/work/example"}' | uv run clo activity
```

Reopen the report to verify the outcome.

See the [product requirements](docs/PRD.md) and [architecture](docs/architecture.md) for responsibilities and limitations.
