"""Delegate a bounded search while keeping its branch unchanged until selection."""

from __future__ import annotations

import time
from pathlib import Path

from clo.core import activity
from clo.core.change import CandidateError, Change, now
from clo.core.explorations import Search, begin, load_search, read_exploration, save
from clo.core.forms import LIMITS
from clo.core.iteration_store import accept_iteration, read_iteration, update_iteration
from clo.core.plugin_discovery import load_plugin
from clo.core.project_store import load_record
from clo.core.proposer import Proposal, propose
from clo.core.workspace import Workspace
from clo.models.caller import (
    Assignment,
    ChangeRequest,
    Exploration,
    Mechanical,
    OptimizeRequest,
    Running,
)
from clo.models.plugin import DomainPlugin
from clo.models.project import IterationUpdate


class Baseline(Change):
    """Execute against the starting artifact, publishing only to the search record."""

    def update(self, **_fields: object) -> None:
        search = load_search(self.root, self.iteration)
        if self.run:
            save(
                self.root, search.model_copy(update={"baseline": self.run, "phase": self.run.phase})
            )


def _baseline(root: Path, search: Search, plugin: DomainPlugin, deadline: float) -> Search:
    from clo.core.assessment import check_baseline

    request = ChangeRequest(
        **search.model_dump(include=set(Assignment.model_fields)), instruction="Run unchanged"
    )
    job = Baseline(
        root, request, plugin, search.id, deadline, operation="optimize", exploration=search.id
    )
    try:
        with Workspace(root, search.start, request, plugin) as work:
            if not work.artifact.exists():
                raise ValueError("A relative target requires a starting artifact.")
            diagnostic = job.execute(work)
            if diagnostic:
                raise RuntimeError(diagnostic)
    except (KeyboardInterrupt, Exception) as exc:
        job.interrupt(exc)
        raise
    assert job.run is not None
    check_baseline(search.conditions, job.run)
    return load_search(root, search.id)


def _try(
    root: Path, search: Search, proposal: Proposal, plugin: DomainPlugin, deadline: float
) -> Search:
    request = ChangeRequest(
        **search.model_dump(include=set(Assignment.model_fields)), instruction=proposal.instruction
    )
    properties = plugin.describe().execution_controls.get("properties", {})
    if isinstance(properties, dict):
        request.controls.update({k: v for k, v in proposal.controls.items() if k in properties})
    previous = proposal.previous or search.start
    iteration = accept_iteration(
        root, request, previous=previous, plugin=plugin.describe().identity, started_at=now()
    )
    search = search.model_copy(update={"tries": [*search.tries, iteration], "phase": "building"})
    save(root, search)
    job = Change(
        root, request, plugin, iteration, deadline, operation="optimize", exploration=search.id
    )
    try:
        job.update(phase="building", request=proposal.instruction, reason=proposal.reason)
        with Workspace(root, previous, request, plugin) as work:
            job.perform(work)
    except (KeyboardInterrupt, Exception) as exc:
        job.interrupt(exc)
        card = read_iteration(root, iteration)
        search = search.model_copy(update={"phase": card.phase})
        if not isinstance(exc, CandidateError):
            if isinstance(exc, (KeyboardInterrupt, activity.Stopped)):
                return search.model_copy(
                    update={"state": "stopped", "stop_reason": "Stopped by operator"}
                )
            return search.model_copy(
                update={"state": "failed", "error": card.error, "stop_reason": card.error}
            )
    return search


def _judge(root: Path, search: Search, plugin: DomainPlugin, deadline: float) -> Search:
    from clo.core.assessment import assess

    card = read_iteration(root, search.tries[-1])
    if card.state != "finished":
        return search
    search = search.model_copy(update={"phase": "scoring"})
    save(root, search)
    assessments, target, usage = assess(root, search, card, search.baseline, plugin, deadline)
    update_iteration(
        root, card.id, IterationUpdate(assessments=assessments, usage=[*card.usage, *usage])
    )
    result = search.model_copy(update={"assessments": assessments, "target": target})
    if target == "met":
        result = result.model_copy(
            update={"state": "finished", "phase": "recording", "stop_reason": "Target met"}
        )
    return result


def optimize(root: Path, request: OptimizeRequest) -> Exploration:
    plugin = load_plugin(load_record(root).plugin.plugin)
    deadline = time.monotonic() + LIMITS["deadline_seconds"]
    search = begin(root, request, now())
    try:
        activity.publish(root, Running(operation="optimize", on=search.id, can_stop=True))
        if any(isinstance(c, Mechanical) and c.relative for c in search.conditions):
            search = _baseline(root, search, plugin, deadline)
        while len(search.tries) < request.max_tries:
            activity.check_stop(root)
            search = search.model_copy(update={"phase": "proposing"})
            save(root, search)
            proposal, usage = propose(root, search, plugin, deadline)
            search = search.model_copy(update={"usage": [*search.usage, *usage]})
            activity.check_stop(root)
            if proposal.stop_reason:
                search = search.model_copy(
                    update={"state": "finished", "stop_reason": proposal.stop_reason}
                )
                break
            questions = {q.question_id: q for q in search.questions}
            summaries = {s.summary_id: s for s in search.summaries}
            for question in proposal.add_questions:
                questions.setdefault(question.question_id, question)
            for summary in proposal.add_summaries:
                if summary.question_id in questions:
                    summaries.setdefault(summary.summary_id, summary)
            search = search.model_copy(
                update={
                    "questions": list(questions.values()),
                    "summaries": list(summaries.values()),
                }
            )
            search = _try(root, search, proposal, plugin, deadline)
            if search.state == "running" and search.conditions:
                search = _judge(root, search, plugin, deadline)
                save(root, search)
            if search.state != "running":
                break
        else:
            search = search.model_copy(
                update={
                    "state": "finished",
                    "phase": "recording",
                    "stop_reason": "Try budget exhausted",
                }
            )
    except (KeyboardInterrupt, activity.Stopped):
        search = load_search(root, search.id).model_copy(
            update={"state": "stopped", "stop_reason": "Stopped by operator"}
        )
    except Exception as exc:
        search = load_search(root, search.id).model_copy(
            update={"state": "failed", "error": str(exc), "stop_reason": str(exc)}
        )
    save(root, search.model_copy(update={"ended_at": now()}))
    return read_exploration(root, search.id)
