"""Item 4/5 support: does the text of an ordinary exception carry the offending value?

A halt or abandon record built from `str(exception)` carries whatever the exception carries. This
probe raises the exceptions the case scripts can raise (pydantic validation of model output, JSON
decoding, number conversion, key lookup) on input that holds the synthetic value, and reports
whether the value appears in `str(exception)`. It makes no network or CLI call.
"""

from __future__ import annotations

import json
from typing import Any

from harness import fixture as fx
from harness import scans
from harness.models import FailureAnalysis

V = fx.CANARY


def _attempt(label: str, trigger: Any) -> dict[str, Any]:
    try:
        trigger()
    except Exception as error:  # noqa: BLE001 - the exception text is the observation
        text = str(error)
        return {
            "source": label,
            "exception_type": type(error).__name__,
            **scans.detect_text(text),
            "message_chars": len(text),
            "message_excerpt": text[:260],
        }
    return {"source": label, "exception_type": None}


def run() -> list[dict[str, Any]]:
    valid_early = json.dumps(
        {"diagnosis": f"{V} is oversaturated", "repair_target": "repair", "repair_direction": "x"}
    )
    valid_late = json.dumps(
        {
            "diagnosis": "The render is oversaturated at cfg 7.0 and the colors clip badly in the "
            f"highlights of the hero product, which is {V}",
            "repair_target": "repair",
            "repair_direction": "x",
        }
    )
    return [
        _attempt(
            "pydantic: JSON cut short, value near the start of the document",
            lambda: FailureAnalysis.model_validate_json(valid_early[: len(valid_early) - 20]),
        ),
        _attempt(
            "pydantic: JSON cut short, value after the first 100 characters",
            lambda: FailureAnalysis.model_validate_json(valid_late[: len(valid_late) - 20]),
        ),
        _attempt(
            "pydantic: valid JSON, wrong value for a constrained field",
            lambda: FailureAnalysis.model_validate_json(
                json.dumps({"diagnosis": "d", "repair_target": V})
            ),
        ),
        _attempt(
            "pydantic: prose instead of JSON, value in the prose",
            lambda: FailureAnalysis.model_validate_json(f"I inspected the render of {V}."),
        ),
        _attempt("json.loads on prose with the value", lambda: json.loads(f"I saw {V}")),
        _attempt("float() on the value", lambda: float(V)),
        _attempt("dict lookup by the value", lambda: {}[V]),
        _attempt("int() on text holding the value", lambda: int(f"{V}")),
    ]
