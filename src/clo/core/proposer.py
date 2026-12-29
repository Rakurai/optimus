"""The proposer role: decide the next directed change of an exploration."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from pydantic import BaseModel

from clo.core import activity
from clo.core.explorations import Search
from clo.core.forms import LOCAL_ATTEMPTS
from clo.core.iteration_store import read_history, read_iteration
from clo.core.project_store import INITIAL_ID, artifact_copy_path, load_record
from clo.core.roles import RoleError, commission
from clo.core.transcripts import SessionRef
from clo.models.caller import Iteration
from clo.models.plugin import DomainPlugin, GuidanceContext, RoleUsage


class Proposal(BaseModel):
    instruction: str
    reason: str
    previous: str | None = None
    stop_reason: str | None = None


def _succeeded(card: Iteration) -> bool:
    return card.state == "finished" and bool(card.artifact) and any(r.file_count for r in card.runs)


def _recorded(root: Path, base: str | None, cards: dict[str, Iteration]) -> str | None:
    """The recorded copy of a base's artifact, if it has one."""
    if base == INITIAL_ID:
        name = load_record(root).initial_artifact
    elif base in cards and cards[base].artifact:
        name = Path(cards[base].artifact or "").name
    else:
        name = read_iteration(root, base).artifact if base else None
        name = Path(name).name if name else None
    return str(artifact_copy_path(root, base, name)) if base and name else None


def _describe(card: Iteration) -> dict[str, object]:
    return {
        "id": card.id,
        "based_on": card.previous,
        "instruction": card.request,
        "reason": card.reason,
        "state": card.state,
        "has_artifact": bool(card.artifact),
        "results": [s.model_dump() for s in card.combined],
        "lesson": card.lesson,
        "error": card.error,
    }


def propose(
    root: Path, search: Search, plugin: DomainPlugin, deadline: float
) -> tuple[Proposal, list[RoleUsage]]:
    """Ask the proposer for the next change; raises when no usable proposal comes back."""
    cards = {i: read_iteration(root, i) for i in search.tries}
    tries = list(cards.values())
    won = any(_succeeded(c) for c in tries)
    pending_idea = search.first_idea if search.first_idea and not won else None
    bases = ([search.start] if search.start else []) + [c.id for c in tries if c.artifact]
    latest = next((c.id for c in reversed(tries) if c.artifact), search.start)
    history = [
        _describe(c) for c in read_history(root, search.branch).items if isinstance(c, Iteration)
    ]

    desc = plugin.describe()
    prompt = (
        f"Decide the next directed change to the {desc.artifact} (allowed surface: "
        f"{desc.surface}). Read the recorded artifacts you need; do not edit anything.\n"
        f"Goal: {search.goal}\nScope: {search.scope}\nContext: {search.context}\n"
        f"Budget: {search.max_tries - len(tries)} of {search.max_tries} tries left, "
        f"{max(0, deadline - time.monotonic()):.0f} seconds left.\n"
        f"Objective: {search.objective.model_dump_json() if search.objective else 'none'}\n"
        f"Current artifact: {_recorded(root, latest, cards) or 'none'} (try or start {latest})\n"
        f"Possible bases (earlier ones are allowed): "
        f"{[(b, _recorded(root, b, cards)) for b in bases]}\n"
        f"Tries in this exploration: {json.dumps([_describe(c) for c in tries], default=str)}\n"
        f"Branch history, newest first: {json.dumps(history, default=str)}\n"
    )
    if pending_idea:
        prompt += (
            f"No try has succeeded yet, so the instruction must carry out this idea: "
            f"{pending_idea}\n"
        )
    prompt += (
        'Return only a JSON object: {"instruction": the change to make, "reason": why, '
        '"previous": the id of the base to change (null for the start), "stop_reason": '
        "null, or why no further change is worth trying (then instruction is empty)}."
    )

    context = GuidanceContext(project_dir=root, settings=search.controls, operation="optimize")
    integration = os.environ.get("CLO_INTEGRATION_FALLBACK") == "1"
    usage: list[RoleUsage] = []
    attempt = 0
    while True:
        activity.check_stop(root)
        if deadline - time.monotonic() <= 0:
            raise TimeoutError("Operation deadline reached")
        fallback = integration and attempt >= LOCAL_ATTEMPTS
        try:
            text, used = commission(
                plugin,
                "proposer",
                context,
                prompt,
                deadline=deadline,
                session=SessionRef(root, exploration=search.id),
                fallback=fallback,
            )
            usage.append(used)
            proposal = Proposal.model_validate_json(text[text.index("{") : text.rindex("}") + 1])
            if pending_idea:
                proposal.stop_reason = None
            if not proposal.stop_reason and not proposal.instruction.strip():
                raise ValueError("The proposal has no instruction.")
            if proposal.previous is not None and proposal.previous not in bases:
                raise ValueError(f"Unknown base '{proposal.previous}'.")
            return proposal, usage
        except (RoleError, ValueError):
            activity.check_stop(root)
            if not integration or fallback:
                raise
            attempt += 1
