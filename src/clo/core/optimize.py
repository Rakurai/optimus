"""Delegate a bounded search while keeping its branch unchanged until selection."""

from __future__ import annotations

import time
from pathlib import Path

from clo.core import activity
from clo.core.change import Change, now
from clo.core.explorations import Search, begin, read_exploration, save
from clo.core.forms import LIMITS
from clo.core.iteration_store import accept_iteration, read_iteration
from clo.core.plugin_discovery import load_plugin
from clo.core.project_store import load_record
from clo.core.proposer import Proposal, propose
from clo.core.workspace import Workspace
from clo.models.caller import Assignment, ChangeRequest, Exploration, OptimizeRequest, Running
from clo.models.plugin import DomainPlugin


def _try(
    root: Path, search: Search, proposal: Proposal, plugin: DomainPlugin, deadline: float
) -> Search:
    request = ChangeRequest(
        **search.model_dump(include=set(Assignment.model_fields)), instruction=proposal.instruction
    )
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
        if not isinstance(exc, ValueError):
            if isinstance(exc, (KeyboardInterrupt, activity.Stopped)):
                return search.model_copy(
                    update={"state": "stopped", "stop_reason": "Stopped by operator"}
                )
            return search.model_copy(
                update={"state": "failed", "error": card.error, "stop_reason": card.error}
            )
    return search


def optimize(root: Path, request: OptimizeRequest) -> Exploration:
    plugin = load_plugin(load_record(root).plugin.plugin)
    deadline = time.monotonic() + LIMITS["deadline_seconds"]
    search = begin(root, request, now())
    try:
        activity.publish(root, Running(operation="optimize", on=search.id, can_stop=True))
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
            search = _try(root, search, proposal, plugin, deadline)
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
        search = search.model_copy(
            update={"state": "stopped", "stop_reason": "Stopped by operator"}
        )
    except Exception as exc:
        search = search.model_copy(
            update={"state": "failed", "error": str(exc), "stop_reason": str(exc)}
        )
    save(root, search.model_copy(update={"ended_at": now()}))
    return read_exploration(root, search.id)
