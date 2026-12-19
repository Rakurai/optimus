"""Tests for the adapter registry and PlatformAdapter protocol."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from clo.adapters.registry import AdapterLoadError, load_adapter
from clo.models.manifest import Manifest
from clo.models.policy import Policy


FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _make_manifest(**kwargs: Any) -> Manifest:
    base = {
        "id": "test-plugin",
        "name": "Test",
        "runtime": {"type": "cli", "entrypoint": "python plugin/run.py"},
        "surface": [],
    }
    base.update(kwargs)
    return Manifest.model_validate(base)


def _make_policy(**kwargs: Any) -> Policy:
    base = {"objective": {"primary_metric": "accuracy"}}
    base.update(kwargs)
    return Policy.model_validate(base)


class TestLoadAdapter:


    def test_entry_point_missing_raises(self) -> None:
        manifest = _make_manifest(platform="no-such-platform")
        with pytest.raises(AdapterLoadError, match="No entry point"):
            load_adapter(manifest)


