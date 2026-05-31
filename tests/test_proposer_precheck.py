from __future__ import annotations

from pathlib import Path


from clo.core.proposer_precheck import (
    check_surface_compliance,
    check_syntax,
    is_path_in_surface,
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


class TestIsPathInSurface:
    def test_exact_file_match(self) -> None:
        surface = _make_surface()
        assert is_path_in_surface("plugin/prompts/main.md", surface)

    def test_directory_entry(self) -> None:
        surface = _make_surface()
        assert is_path_in_surface("plugin/prompts/new_prompt.md", surface)

    def test_outside_surface(self) -> None:
        surface = _make_surface()
        assert not is_path_in_surface("plugin/run.py", surface)
        assert not is_path_in_surface("other/file.txt", surface)

    def test_nested_directory(self) -> None:
        surface = _make_surface()
        assert is_path_in_surface("plugin/prompts/subdir/deep.md", surface)


class TestSurfaceCompliance:
    def test_all_files_in_surface(self) -> None:
        surface = _make_surface()
        errors = check_surface_compliance(
            ["plugin/prompts/main.md", "plugin/config/runtime.json"],
            surface,
        )
        assert errors == []

    def test_file_outside_surface(self) -> None:
        surface = _make_surface()
        errors = check_surface_compliance(
            ["plugin/prompts/main.md", "plugin/run.py"],
            surface,
        )
        assert len(errors) == 1
        assert errors[0].path == "plugin/run.py"
        assert errors[0].category == "surface"


class TestSyntaxValidation:
    def test_valid_json(self, tmp_path: Path) -> None:
        f = tmp_path / "test.json"
        f.write_text('{"key": "value"}')
        assert check_syntax(f) == []

    def test_invalid_json(self, tmp_path: Path) -> None:
        f = tmp_path / "test.json"
        f.write_text("{invalid")
        errors = check_syntax(f)
        assert len(errors) == 1
        assert errors[0].category == "syntax"

    def test_valid_yaml(self, tmp_path: Path) -> None:
        f = tmp_path / "test.yaml"
        f.write_text("key: value\nlist:\n  - item1\n")
        assert check_syntax(f) == []

    def test_invalid_yaml(self, tmp_path: Path) -> None:
        f = tmp_path / "test.yaml"
        f.write_text("key: [\ninvalid")
        errors = check_syntax(f)
        assert len(errors) == 1

    def test_valid_python(self, tmp_path: Path) -> None:
        f = tmp_path / "test.py"
        f.write_text("def hello():\n    return 'world'\n")
        assert check_syntax(f) == []

    def test_invalid_python(self, tmp_path: Path) -> None:
        f = tmp_path / "test.py"
        f.write_text("def hello(\n    return")
        errors = check_syntax(f)
        assert len(errors) == 1

    def test_unknown_extension_skips(self, tmp_path: Path) -> None:
        f = tmp_path / "test.txt"
        f.write_text("anything goes here {{{")
        assert check_syntax(f) == []


class TestResolveEffectiveSurface:
    def test_no_constraints(self) -> None:
        surface = _make_surface()
        manifest = Manifest(
            id="test",
            name="Test",
            runtime={"type": "cli", "entrypoint": "run.py"},
            evaluation={"evaluator": "eval.py"},
            surface=surface,
        )
        policy = Policy(objective={"primary_metric": "f1"})
        result = resolve_effective_surface(manifest, policy)
        assert len(result) == 3

    def test_filter_by_allowed_ids(self) -> None:
        surface = _make_surface()
        manifest = Manifest(
            id="test",
            name="Test",
            runtime={"type": "cli", "entrypoint": "run.py"},
            evaluation={"evaluator": "eval.py"},
            surface=surface,
        )
        policy = Policy(
            objective={"primary_metric": "f1"},
            surface_constraints=SurfaceConstraints(allowed_ids=["prompt.main"]),
        )
        result = resolve_effective_surface(manifest, policy)
        assert len(result) == 1
        assert result[0].id == "prompt.main"

    def test_filter_by_allowed_kinds(self) -> None:
        surface = _make_surface()
        manifest = Manifest(
            id="test",
            name="Test",
            runtime={"type": "cli", "entrypoint": "run.py"},
            evaluation={"evaluator": "eval.py"},
            surface=surface,
        )
        policy = Policy(
            objective={"primary_metric": "f1"},
            surface_constraints=SurfaceConstraints(allowed_kinds=["json_config"]),
        )
        result = resolve_effective_surface(manifest, policy)
        assert len(result) == 1
        assert result[0].id == "config.runtime"
