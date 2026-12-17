"""One experimenter conversation: a Claude Agent SDK client bound to a candidate worktree.

This is the only module that imports ``claude_agent_sdk``. :func:`open_conversation` opens the
client with the endpoint environment and a fresh scratch configuration directory, and closes it on
every exit (success, failure, cancellation): the SDK child process ends and the scratch directory
is removed. The client exposes only the file tools, loads no settings, and runs in ``dontAsk``
mode with permission rules from :mod:`clo.core.permission_scope`: reads are limited to the
worktree and writes to the surface, so any other tool call is denied inside the turn.
:meth:`Conversation.send` is the only way to send a turn; it accepts only
:class:`~clo.core.release.Released` and passes the audit hook around every turn.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from importlib import resources
from pathlib import Path
from typing import Literal, cast

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionMode,
    ResultMessage,
)
from pydantic import ValidationError

from clo.core.audit import AuditLog, Outcome
from clo.core.endpoint import Endpoint
from clo.core.permission_scope import find_links, scope_rules
from clo.core.release import Released
from clo.models.conversation import TurnReply
from clo.models.manifest import SurfaceEntry
from clo.models.policy import OptimizerConfig

ROLE = "experimenter"
FILE_TOOLS = ["Read", "Write", "Edit", "Glob", "Grep"]
# The bundled CLI accepts "dontAsk" and the SDK passes the string through, but the SDK's
# ``PermissionMode`` type does not list it.
DONT_ASK = cast("PermissionMode", "dontAsk")


HaltKind = Literal[
    "api_error",
    "authentication_failed",
    "deadline_exceeded",
    "interrupted_stream",
    "unclassified",
]


class TurnFailed(Exception):  # noqa: N818 - the name is fixed by the design
    """A turn did not end in a valid structured reply. ``subtype`` is the SDK result subtype
    (or ``structured_output_invalid`` / ``no_result``).

    ``halt_kind`` is ``None`` when the reply is missing or malformed, which the iteration
    abandons; otherwise it names the ending that halts the run.
    """

    def __init__(self, subtype: str, is_error: bool, halt_kind: HaltKind | None = None) -> None:
        super().__init__(f"turn ended without a structured reply: {subtype}")
        self.subtype = subtype
        self.is_error = is_error
        self.halt_kind = halt_kind


def _classify(subtype: str, is_error: bool, assistant_error: str | None) -> HaltKind | None:
    """Classify a turn ending that carries no valid reply, never from ``subtype`` alone."""
    if is_error:
        return "authentication_failed" if assistant_error == "authentication_failed" else "api_error"
    if subtype == "error_during_execution":
        return "interrupted_stream"
    if subtype in ("success", "error_max_turns"):
        return None
    return "unclassified"


class Conversation:
    """An open conversation. Obtain one from :func:`open_conversation`."""

    def __init__(
        self,
        client: ClaudeSDKClient,
        *,
        audit: AuditLog,
        experiment_id: str,
        endpoint_name: str,
        deadline_seconds: int,
    ) -> None:
        self._client = client
        self._audit = audit
        self._experiment_id = experiment_id
        self._endpoint_name = endpoint_name
        self.deadline_seconds = deadline_seconds  # stored; enforced in slice 5

    async def send(self, turn: Released) -> TurnReply:
        """Send one released turn and return its validated structured reply."""
        started = time.monotonic()
        outcome: Outcome = "cancelled"
        try:
            try:
                reply = await self._exchange(turn)
            except Exception:
                outcome = "failed"
                raise
            outcome = "completed"
            return reply
        finally:
            self._audit.append(
                experiment_id=self._experiment_id,
                role=ROLE,
                endpoint=self._endpoint_name,
                outcome=outcome,
                duration_seconds=time.monotonic() - started,
            )

    async def _exchange(self, turn: Released) -> TurnReply:
        await self._client.query(turn.text)
        assistant_error: str | None = None
        async for message in self._client.receive_response():
            if isinstance(message, AssistantMessage) and message.error:
                assistant_error = str(message.error)
            if not isinstance(message, ResultMessage):
                continue
            if message.subtype != "success" or message.is_error:
                kind = _classify(message.subtype, message.is_error, assistant_error)
                raise TurnFailed(message.subtype, message.is_error, kind)
            try:
                return TurnReply.model_validate(message.structured_output)
            except ValidationError as exc:
                raise TurnFailed("structured_output_invalid", False) from exc
        raise TurnFailed("no_result", True, "unclassified")


def _system_prompt() -> str:
    return (
        resources.files("clo.prompts").joinpath("experimenter_system.md").read_text("utf-8")
    )


@asynccontextmanager
async def open_conversation(
    worktree: Path,
    *,
    endpoint: Endpoint,
    optimizer: OptimizerConfig,
    audit: AuditLog,
    experiment_id: str,
    surface: Sequence[SurfaceEntry] = (),
) -> AsyncIterator[Conversation]:
    """Open one conversation for the candidate ``worktree``; close it on every exit.

    ``surface`` is the set of entries the conversation may write. Reads stay inside the worktree.
    An empty surface leaves nothing writable.
    """
    real_worktree = worktree.resolve()
    rules = scope_rules(real_worktree, surface, find_links(real_worktree))
    parent = optimizer.config_dir
    if parent is not None:
        parent.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="clo-conversation-", dir=parent))
    client: ClaudeSDKClient | None = None
    try:
        options = ClaudeAgentOptions(
            cwd=worktree,
            tools=list(FILE_TOOLS),
            permission_mode=DONT_ASK,
            allowed_tools=rules.allow,
            disallowed_tools=rules.deny,
            setting_sources=[],
            max_turns=optimizer.turn_max_turns,
            model=endpoint.model,
            system_prompt=_system_prompt(),
            output_format={"type": "json_schema", "schema": TurnReply.model_json_schema()},
            env=endpoint.environment(scratch),
        )
        client = ClaudeSDKClient(options)
        await client.connect()
        yield Conversation(
            client,
            audit=audit,
            experiment_id=experiment_id,
            endpoint_name=endpoint.name,
            deadline_seconds=optimizer.turn_deadline_seconds,
        )
    finally:
        try:
            if client is not None:
                await client.disconnect()
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
