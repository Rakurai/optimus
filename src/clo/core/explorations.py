"""Store each exploration as a request and a chronological list of try IDs."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pydantic import Field

from clo.core import activity
from clo.core.iteration_store import UnknownIterationError, read_iteration
from clo.core.project_store import load_record, store_record, touch_watch, write_atomic
from clo.models.caller import Assessment, Exploration, OptimizeRequest, Phase, Run, State, Verdict
from clo.models.plugin import RoleUsage


class Search(OptimizeRequest):
    id: str
    baseline: Run | None = None
    target: Verdict | None = None
    assessments: list[Assessment] = Field(default_factory=list)
    started_at: datetime
    ended_at: datetime | None = None
    start: str | None
    tries: list[str] = Field(default_factory=list)
    state: State = "running"
    phase: Phase = "proposing"
    stop_reason: str | None = None
    selected: str | None = None
    usage: list[RoleUsage] = Field(default_factory=list)
    error: str | None = None


def save(root: Path, search: Search) -> None:
    folder = root / "explorations"
    folder.mkdir(exist_ok=True)
    write_atomic(folder / f"{search.id}.json", search.model_dump_json(indent=2) + "\n")
    touch_watch(root)


def begin(root: Path, request: OptimizeRequest, started_at: datetime) -> Search:
    record = load_record(root)
    start = next(b.current for b in record.branches if b.name == request.branch)
    number = record.next_exploration
    store_record(root, record.model_copy(update={"next_exploration": number + 1}))
    search = Search(
        **request.model_dump(),
        target="inconclusive" if request.conditions else None,
        id=f"e{number}",
        start=start,
        started_at=started_at,
    )
    save(root, search)
    return search


def searches(root: Path) -> list[Search]:
    return [
        Search.model_validate_json(p.read_bytes()) for p in (root / "explorations").glob("e*.json")
    ]


def load_search(root: Path, eid: str) -> Search:
    for s in searches(root):
        if s.id == eid:
            return s
    raise UnknownIterationError(eid)


def reserved(root: Path, branch: str) -> bool:
    discarded = load_record(root).discarded_explorations
    return any(
        s.branch == branch and s.selected is None and s.id not in discarded for s in searches(root)
    )


def read_exploration(root: Path, eid: str) -> Exploration:
    running = activity.current(root)
    s = load_search(root, eid)
    cards = [read_iteration(root, i) for i in s.tries]
    choices: list[str] = []
    actions: list[str] = []
    if (
        s.state != "running"
        and s.selected is None
        and eid not in load_record(root).discarded_explorations
    ):
        choices = ([s.start] if s.start else []) + [
            t.id for t in cards if t.state == "finished" and t.artifact
        ]
        if not running:
            actions.append("discard")
        if choices and not running:
            actions.append("apply")
    if running and running.on == eid and running.can_stop:
        actions.append("stop")
    baseline = s.baseline
    usage = s.usage + [u for card in cards for u in card.usage]
    if baseline:
        usage.extend(baseline.usage)
        baseline = baseline.model_copy(update={"output_dir": str(root / baseline.output_dir)})
    phase = cards[-1].phase if cards and cards[-1].state == "running" else s.phase
    return Exploration.model_validate(
        {
            **s.model_dump(),
            "kind": "exploration",
            "tries": cards,
            "choices": choices,
            "actions": actions,
            "phase": phase,
            "usage": usage,
            "baseline": baseline,
        }
    )
