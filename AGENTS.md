# Optimus
Optimus coordinates agents and owns project state for executable artifacts.
Read docs/PRD.md for intended behavior and docs/architecture.md for current structure.
docs/caller-contract.md defines the CLI. docs/plugin-contract.md defines domain plugins.
src/clo/models/caller.py and plugin.py define the wire types.
Use uv sync --dev, uv run clo --help and make check-fast.
Check lint and types before merging local work. Use focused tests where useful.
Work locally. Do not push or open pull requests.
Trust installed plugins and callers. Show the real cause of a failure.
Prefer SDK features and established libraries to custom machinery.
Use separate roles and agent execution. Leave hook execution in the contract.
Record samples as the executor reports them. Do not verify the executor's work.
Keep ordinary project records and full copies of each iteration's artifact.
No migrations, compatibility layers or format versions.
Keep domain knowledge in plugins and presentation in callers.
