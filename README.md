# Optimus

Optimus pursues a bounded experimental goal and reports the evidence behind each decision.
It commissions operations through the local Loam service. Trellis is optional.

- [Product requirements](docs/PRD.md)
- [Contract 4](docs/contracts/optimus-caller.md)
- [Architecture and CLI conventions](docs/architecture.md)
- [Loam service](../loam/docs/contracts/loam-service.md)

Keep Loam alongside this checkout. Use Python 3.13, `uv sync --dev` and
`make check-fast`. To inspect a project, pipe a JSON object containing
its absolute `project` path to `uv run clo list`. Add an exploration `id`
for `uv run clo read` or `uv run clo stop`. Supply a `mandate` to
`uv run clo start`. Accepted work continues after the terminal closes.

Loam must be running for new explorations. Set `LOAM_URL` if needed.
Reasoning uses local Qwen by default. Set `CLO_MODEL`, `ANTHROPIC_BASE_URL`
and `CLO_MODEL_TURNS` to adjust the model, endpoint and turn limit.
Review private reasoning transcripts via the project's
`.optimus/agents/index.jsonl`. Keep these files private when sharing work.
