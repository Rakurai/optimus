"""Credential masking in a propagated platform failure."""

from __future__ import annotations

import pytest

from clo.adapters.base_adapter import (
    PlatformFailure,
    platform_call,
)

KEY = "sk-test-Qz9wK3mXv7"


def _raise(exc: BaseException) -> None:
    raise exc


def test_the_credential_in_an_exception_message_is_masked() -> None:
    with pytest.raises(PlatformFailure) as caught:
        platform_call(
            PlatformFailure, "runner", KEY, _raise, RuntimeError(f"auth {KEY} was refused")
        )

    assert KEY not in str(caught.value)
    assert "was refused" in str(caught.value)
