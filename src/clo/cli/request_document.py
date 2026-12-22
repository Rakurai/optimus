"""The request document a caller-contract command reads, and the flags merged into it."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pydantic import JsonValue

from clo.core.operation_error import OperationError


def refuse_request(code: str, correction: str, path: str = "request") -> OperationError:
    return OperationError(
        "INVALID_REQUEST",
        "input",
        "The request document cannot be used.",
        "Correct the request document and run again.",
        {"errors": [{"path": path, "code": code, "correction": correction}]},
    )


def read_request(source: str | None) -> dict[str, JsonValue]:
    """The request document: empty when absent, stdin for ``-``; refused when unusable."""
    if source is None:
        return {}
    try:
        text = sys.stdin.read() if source == "-" else Path(source).read_text()
    except (OSError, UnicodeDecodeError) as error:
        raise refuse_request(
            "FIELD_VALUE", f"Give a readable request file or - for stdin ({type(error).__name__})."
        ) from error
    if not text.strip():
        return {}
    try:
        document = json.loads(text)
    except ValueError as error:
        raise refuse_request("FIELD_VALUE", "Give the request as valid JSON.") from error
    if not isinstance(document, dict):
        raise refuse_request("FIELD_TYPE", "Give the request as a JSON object.")
    return document


def merge_flags(
    request: dict[str, JsonValue], flags: dict[str, JsonValue | None]
) -> dict[str, JsonValue]:
    """The request with each given flag as its key; a key given both ways is refused."""
    merged = dict(request)
    for key, value in flags.items():
        if value is None:
            continue
        if key in merged:
            raise refuse_request(
                "FIELD_VALUE", f"Give {key} by the flag or in the request, not both.", key
            )
        merged[key] = value
    return merged
