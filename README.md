# Optimus

Optimus coordinates independent agents that change, run and evaluate executable artifacts.
A domain plugin supplies tools and guidance. Each project is a folder containing history,
outputs and an independent copy of each recorded artifact.

Install the CLI with `uv sync --dev` and install the desired plugin in the same environment.
Use `uv run clo --help` to list available commands and `make check-fast` for lint and types.

- [Product requirements](docs/PRD.md)
- [Caller contract](docs/caller-contract.md)
- [Plugin contract](docs/plugin-contract.md)
- [Architecture](docs/architecture.md)
