"""The one exception a caller-facing operation raises to end with an error document."""

from __future__ import annotations

from pydantic import JsonValue

from clo.models.caller import ErrorCode, Stage


class OperationError(Exception):
    """An operation ended with an error. It carries the fields of an error document that the
    operation knows, including the run id and pinned revision once it has them; the command boundary adds the operation, category, disposition and exit code."""

    def __init__(
        self,
        code: ErrorCode,
        stage: Stage,
        message: str,
        guidance: str,
        details: dict[str, JsonValue] | None = None,
    ) -> None:
        super().__init__(message)
        self.code: ErrorCode = code
        self.stage: Stage = stage
        self.message = message
        self.guidance = guidance
        self.details = details
        self.run_id: str | None = None
        self.pinned_revision: str | None = None
