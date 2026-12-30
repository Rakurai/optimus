> Historical MVP document. Superseded by the [current PRD](../PRD.md) and [Contract 4](../contracts/optimus-caller.md).

# Architecture

The Typer CLI reads JSON requests and returns the caller types in `src/clo/models/caller.py`.
Installed plugins register factories through `clo.plugins`. The plugin supplies domain expertise
and role equipment. Optimus owns the SDK conversations and project records.

The project store keeps `project.json`, a watch file, and one record per iteration. Each card
records its actual predecessor independently of branch selection. Snapshots in `artifacts/`
are independent of both working copies and editable exports in `exports/`. Reads restore a
missing export from its snapshot. Project-owned paths are resolved at read time so projects
can move. External inputs keep their original paths.

The activity lock permits one writer. The watch file signals readers to refresh. Each
executor report updates the active run, and a directed change advances the branch when
its first output arrives. An additional run appends samples without moving that pointer.

Explorations store ordered try IDs. A branch inherits source cards through its chosen
iteration, including failed edits. The proposer chooses the basis for each try. The
branch stays reserved until the operator applies an offered choice. Apply reuses the
recorded result without commissioning a role.

### Private agent transcripts

Each role attempt has a fresh SDK session. Look under the project's
`.optimus/agents/index/` for one JSON record per session ID. Its matching native
transcript is `.optimus/agents/config/projects/<working-directory-key>/<session-id>.jsonl`.
SDK retention is 36,500 days. The index records the role, provider, model, related
work, timing, outcome and available usage. A session that stopped before the SDK
wrote its first message may have only an index record.

Transcripts can contain prompts, tool calls, images and local paths. Treat this
directory as private. It stays separate from workflow exports and branch history.

### Integration, discard and offline inspection

An integration runs an exploration on the receiving branch. Its proposer sees the source
finding and any reference while editing the receiving branch's artifact. Discard releases
a reservation or hides a branch. It leaves stored cards, ancestors and transcripts intact.

Read `explorations/<id>.json` for the requested budget and the ordered list of try IDs.
Each ID consumes one slot. A relative comparison records one baseline on the exploration,
outside that list. Conditions and the last completed assessment stay with the search.

Each `iterations/<id>.json` contains the accepted rubric, answers, effective settings and
input references. Each run, including a baseline, has a matching `assignments/<run-id>.json`
with the plugin revision, measurement definitions, limits and exact rubric at execution.
The attempt directory lives under `outputs/`. Repairs and subsequent runs get new IDs.
The inputs themselves may live outside the folder and are needed only for further work.

To recompute an iteration's combined summaries offline with Optimus installed, run the
following from the project folder. It needs no domain plugin, model or external input.

```python
from pathlib import Path
from clo.core.reports import summarize
from clo.models.project import IterationCard

card = IterationCard.model_validate_json(Path("iterations/i1.json").read_bytes())
print(summarize(card.summaries, [a for run in card.runs for a in run.answers]))
```
