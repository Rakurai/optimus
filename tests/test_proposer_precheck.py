from __future__ import annotations


from clo.core.proposer_precheck import (
    resolve_effective_surface,
)
from clo.models.manifest import Manifest, SurfaceEntry
from clo.models.policy import Policy, SurfaceConstraints


def _make_surface() -> list[SurfaceEntry]:
    return [
        SurfaceEntry(id="prompt.main", kind="prompt", path="plugin/prompts/main.md"),
        SurfaceEntry(id="prompts.*", kind="prompt", path="plugin/prompts/", directory=True),
        SurfaceEntry(id="config.runtime", kind="json_config", path="plugin/config/runtime.json"),
    ]


class TestResolveEffectiveSurface:


    def test_filter_by_allowed_kinds(self) -> None:
        surface = _make_surface()
        manifest = Manifest(
            id="test",
            name="Test",
            runtime={"type": "cli", "entrypoint": "run.py"},
            surface=surface,
        )
        policy = Policy(
            objective={"primary_metric": "f1"},
            surface_constraints=SurfaceConstraints(allowed_kinds=["json_config"]),
        )
        result = resolve_effective_surface(manifest, policy)
        assert len(result) == 1
        assert result[0].id == "config.runtime"
