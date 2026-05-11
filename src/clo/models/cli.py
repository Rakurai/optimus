from __future__ import annotations

from pydantic import BaseModel


class CLIError(BaseModel):
    code: str
    message: str
    details: dict[str, object] | None = None
