"""The endpoint seam: one function chooses where an experimenter conversation's model calls go.

``choose_endpoint`` is the only place the base URL, model and credential are decided. This
release has one role (``experimenter``) and one endpoint, built from the policy's ``optimizer``
settings; hosted configuration is refused.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from clo.models.policy import OptimizerConfig

Role = Literal["experimenter"]

_BASE_URL_VARIABLE = "ANTHROPIC_BASE_URL"

_SUPPRESSED = (
    "CLAUDECODE",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
    "AWS_PROFILE",
    "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "ANTHROPIC_SMALL_FAST_MODEL",
    "ANTHROPIC_CUSTOM_HEADERS",
    "ANTHROPIC_BEDROCK_BASE_URL",
    "AWS_BEARER_TOKEN_BEDROCK",
)
"""Inherited switches that would redirect or break the CLI; set to empty for the child."""


class EndpointError(Exception):
    """The configured endpoint cannot be used. ``code`` is ``ENDPOINT_UNSUPPORTED`` or
    ``ENDPOINT_UNCONFIGURED``."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class Endpoint(BaseModel):
    """Where one conversation's model calls go. The credential never appears in a repr."""

    model_config = ConfigDict(frozen=True)

    name: str
    base_url: str | None = None
    model: str | None = None
    api_key: str = Field(repr=False)

    def environment(self, config_dir: Path) -> dict[str, str]:
        """The overrides the CLI child receives on top of the caller's environment."""
        env = dict.fromkeys(_SUPPRESSED, "")
        env["ANTHROPIC_API_KEY"] = self.api_key
        env["CLAUDE_CONFIG_DIR"] = str(config_dir)
        env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
        if self.base_url:
            env[_BASE_URL_VARIABLE] = self.base_url
        return env


def choose_endpoint(
    role: Role, optimizer: OptimizerConfig, environ: Mapping[str, str] | None = None
) -> Endpoint:
    """Choose the endpoint for a conversation of ``role`` from the ``optimizer`` settings.

    Raises :class:`EndpointError` when the configuration is hosted or the credential variable is
    unset or empty. ``environ`` defaults to the process environment.
    """
    if role != "experimenter":
        raise EndpointError("ENDPOINT_UNSUPPORTED", f"No endpoint is defined for role {role}.")
    source = os.environ if environ is None else environ
    if optimizer.hosted:
        raise EndpointError(
            "ENDPOINT_UNSUPPORTED",
            "optimizer.hosted is not supported in this release; set it to false.",
        )
    api_key = source.get(optimizer.api_key_env, "")
    if not api_key:
        raise EndpointError(
            "ENDPOINT_UNCONFIGURED",
            f"The environment variable {optimizer.api_key_env} is unset or empty; "
            "it must hold the credential for the optimizer endpoint.",
        )
    base_url = optimizer.base_url or source.get(_BASE_URL_VARIABLE) or None
    return Endpoint(
        name=optimizer.endpoint_name, base_url=base_url, model=optimizer.model, api_key=api_key
    )
