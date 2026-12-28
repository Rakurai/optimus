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

import asyncio
import contextlib
import logging
import os
import shutil
import signal
import sys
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
    ClaudeSDKError,
    PermissionMode,
    ResultMessage,
)
from claude_agent_sdk import (
    types as sdk_types,
)
from pydantic import ValidationError

from clo.adapters.base_adapter import bounded_cause
from clo.core.audit import AuditLog, Outcome
from clo.core.endpoint import Endpoint
from clo.core.permission_scope import find_links, scope_rules
from clo.core.release import Released
from clo.models.conversation import TurnReply
from clo.models.manifest import SurfaceEntry
from clo.models.policy import OptimizerConfig

log = logging.getLogger(__name__)

ROLE = "experimenter"
DISCONNECT_GRACE_SECONDS = 5.0
RESPONSE_TOO_LONG = "response_too_long"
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
    (or ``structured_output_invalid`` / ``no_result``). A failed disconnect after a usable reply
    carries its own message, since the reply was not missing.

    ``halt_kind`` is ``None`` when the reply is missing or malformed, which the iteration
    abandons; otherwise it names the ending that halts the run.
    """

    def __init__(
        self,
        subtype: str,
        is_error: bool,
        halt_kind: HaltKind | None = None,
        message: str | None = None,
    ) -> None:
        super().__init__(message or f"turn ended without a structured reply: {subtype}")
        self.subtype = subtype
        self.is_error = is_error
        self.halt_kind = halt_kind


def _classify(subtype: str, is_error: bool, assistant_error: str | None) -> HaltKind | None:
    """Classify a turn ending that carries no valid reply, never from ``subtype`` alone.

    The structured-output retry limit arrives with ``is_error`` true, but the model answered and
    its reply did not fit the schema. That is a malformed reply, so it returns ``None`` (the
    iteration abandons) and is checked before the ``is_error`` branch, which halts the run.
    """
    if subtype == "error_max_structured_output_retries":
        return None
    if is_error:
        return "authentication_failed" if assistant_error == "authentication_failed" else "api_error"
    if subtype == "error_during_execution":
        return "interrupted_stream"
    if subtype in ("success", "error_max_turns"):
        return None
    return "unclassified"


def _cut_at_limit(message: sdk_types.StreamEvent) -> bool:
    """True when one response was cut at ``max_response_tokens``. Left alone, the CLI asks the model
    to resume a cut response again and again, so only the turn deadline would end a runaway one."""
    delta = message.event.get("delta")
    return isinstance(delta, dict) and delta.get("stop_reason") == "max_tokens"


def _sdk_failure(stage: str, exc: ClaudeSDKError, secret: str | None) -> TurnFailed:
    """The turn ending for an SDK failure that produced no result.

    The message and the log line carry the stage, the exception class and the exception text,
    with the endpoint credential ``secret`` masked and the text cut to the trace limit. The
    cause is not chained.
    """
    text = bounded_cause(str(exc), secret)
    message = f"the SDK failed at {stage} with no result ({type(exc).__name__}): {text}"
    log.warning("%s", message)
    return TurnFailed(f"sdk_{stage}_failed", True, "unclassified", message)


def _end_child(client: object) -> None:
    """Kill the CLI child at once. The SDK's own close sends SIGTERM and then waits without a
    bound, and a CLI stalled on a model call can outlast that wait by minutes. A client without
    a subprocess transport (a test double) has nothing to end."""
    transport = getattr(client, "_transport", None)
    process = getattr(transport, "_process", None)
    pid = getattr(process, "pid", None)
    if not isinstance(pid, int) or getattr(process, "returncode", 0) is not None:
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.kill(pid, signal.SIGKILL)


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
        secret: str | None = None,
    ) -> None:
        self._secret = secret
        self._client = client
        self._audit = audit
        self._experiment_id = experiment_id
        self._endpoint_name = endpoint_name
        self.deadline_seconds = deadline_seconds

    async def send(self, turn: Released) -> TurnReply:
        """Send one released turn and return its validated structured reply."""
        started = time.monotonic()
        outcome: Outcome = "cancelled"
        try:
            try:
                async with asyncio.timeout(self.deadline_seconds):
                    reply = await self._exchange(turn)
            except TimeoutError:
                outcome = "failed"
                _end_child(self._client)
                raise TurnFailed("deadline_exceeded", False, "deadline_exceeded") from None
            except Exception:
                outcome = "failed"
                _end_child(self._client)
                raise
            except BaseException:
                _end_child(self._client)
                raise
            outcome = "completed"
            return reply
        finally:
            self._append_audit(outcome, time.monotonic() - started, in_flight=outcome != "completed")

    def _append_audit(self, outcome: Outcome, seconds: float, *, in_flight: bool) -> None:
        """Record the turn. A failed append never replaces the cancellation or failure in flight."""
        try:
            self._audit.append(
                experiment_id=self._experiment_id,
                role=ROLE,
                endpoint=self._endpoint_name,
                outcome=outcome,
                duration_seconds=seconds,
            )
        except Exception:
            if not in_flight:
                raise
            log.exception("the audit log could not record a %s turn", outcome)

    async def _exchange(self, turn: Released) -> TurnReply:
        try:
            await self._client.query(turn.text)
        except ClaudeSDKError as exc:
            raise _sdk_failure("query", exc, self._secret) from None
        try:
            return await self._receive()
        except ClaudeSDKError as exc:
            raise _sdk_failure("receive", exc, self._secret) from None

    async def _receive(self) -> TurnReply:
        assistant_error: str | None = None
        async for message in self._client.receive_response():
            if isinstance(message, sdk_types.StreamEvent) and _cut_at_limit(message):
                raise TurnFailed(RESPONSE_TOO_LONG, False)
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
            env={
                **endpoint.environment(scratch),
                "CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(optimizer.max_response_tokens),
            },
            include_partial_messages=True,
        )
        client = ClaudeSDKClient(options)
        try:
            await client.connect()
        except ClaudeSDKError as exc:
            raise _sdk_failure("connect", exc, endpoint.api_key) from None
        yield Conversation(
            client,
            audit=audit,
            experiment_id=experiment_id,
            endpoint_name=endpoint.name,
            deadline_seconds=optimizer.turn_deadline_seconds,
            secret=endpoint.api_key,
        )
    finally:
        in_flight = sys.exc_info()[1] is not None
        try:
            if client is not None:
                try:
                    async with asyncio.timeout(DISCONNECT_GRACE_SECONDS):
                        await client.disconnect()
                except TimeoutError:
                    _end_child(client)
                    log.warning("the CLI did not close within the grace period; killed it")
                except Exception as exc:
                    _end_child(client)
                    log.warning(
                        "the CLI did not disconnect cleanly (%s); killed it", type(exc).__name__
                    )
                    if not in_flight:
                        raise TurnFailed(
                            "sdk_disconnect_failed",
                            True,
                            "unclassified",
                            "the SDK failed to disconnect after a usable reply; "
                            "the reply is not recorded",
                        ) from None
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
