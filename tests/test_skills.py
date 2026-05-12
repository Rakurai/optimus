from __future__ import annotations

import json
from pathlib import Path

from clo.core.git_ops import (
    commit_experiment,
    create_branch,
    experiment_branch_name,
    init_repo,
    run_git,
)
from clo.skills.history_explorer import (
    get_best_experiment,
    get_metrics_trend,
    search_experiments,
)
from clo.skills.memory_reader import (
    read_lessons_script,
    search_memory,
)
from clo.skills.patch_validator import diff_summary, validate_syntax
from clo.skills.patch_writer import write_file
from clo.skills.surface_reader import list_surfaces, read_directory, read_file


def _setup_repo_with_experiments(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    init_repo(repo)
    (repo / "README.md").write_text("test")
    run_git("add", "-A", cwd=repo)
    run_git("commit", "-m", "init", cwd=repo)

    branch = experiment_branch_name("run-test")
    create_branch(branch, cwd=repo)

    commit_experiment(
        run_id="run-test",
        experiment_id="exp-001",
        passed=True,
        hypothesis="Add table headers",
        change_description="Updated prompt",
        primary_metric="f1",
        primary_before=0.7,
        primary_after=0.85,
        metrics_before={"f1": 0.7},
        metrics_after={"f1": 0.85},
        lesson="Headers help",
        cwd=repo,
    )
    commit_experiment(
        run_id="run-test",
        experiment_id="exp-002",
        passed=False,
        hypothesis="Remove whitespace",
        change_description="Trimmed prompt",
        primary_metric="f1",
        primary_before=0.85,
        primary_after=0.6,
        metrics_before={"f1": 0.85},
        metrics_after={"f1": 0.6},
        cwd=repo,
    )
    return repo, branch


class TestHistoryExplorer:
    def test_search_experiments(self, tmp_path: Path) -> None:
        repo, branch = _setup_repo_with_experiments(tmp_path)
        result = search_experiments(branch, str(repo))
        assert "exp-001" in result
        assert "exp-002" in result
        assert "PASSED" in result
        assert "FAILED" in result

    def test_search_experiments_passed_only(self, tmp_path: Path) -> None:
        repo, branch = _setup_repo_with_experiments(tmp_path)
        result = search_experiments(branch, str(repo), passed_only=True)
        assert "exp-001" in result
        assert "exp-002" not in result

    def test_get_metrics_trend(self, tmp_path: Path) -> None:
        repo, branch = _setup_repo_with_experiments(tmp_path)
        result = get_metrics_trend(branch, str(repo))
        assert "exp-001" in result
        assert "0.85" in result

    def test_get_best_experiment(self, tmp_path: Path) -> None:
        repo, branch = _setup_repo_with_experiments(tmp_path)
        policy_json = json.dumps({"objective": {"primary_metric": "f1", "direction": "maximize"}})
        result = get_best_experiment(branch, str(repo), policy_json)
        assert "exp-001" in result
        assert "0.85" in result


class TestMemoryReader:
    def test_empty_memory(self, tmp_path: Path) -> None:
        result = read_lessons_script(str(tmp_path))
        assert "No lessons" in result

    def test_reads_lessons(self, tmp_path: Path) -> None:
        memory_dir = tmp_path / "clo" / "memory"
        memory_dir.mkdir(parents=True)
        (memory_dir / "lessons.md").write_text("## Lesson 1\n\nTable headers help.\n")
        result = read_lessons_script(str(tmp_path))
        assert "Table headers" in result

    def test_search_memory(self, tmp_path: Path) -> None:
        memory_dir = tmp_path / "clo" / "memory"
        memory_dir.mkdir(parents=True)
        (memory_dir / "lessons.md").write_text("## Lesson\n\nTable headers help recall.\n")
        (memory_dir / "failed_directions.md").write_text(
            "## Failed\n\nRemoving headers breaks F1.\n"
        )
        result = search_memory(str(tmp_path), "headers")
        assert "lesson" in result.lower()
        assert "failed" in result.lower()


class TestSurfaceReader:
    def test_list_surfaces(self) -> None:
        manifest = {
            "id": "test",
            "name": "Test",
            "runtime": {"type": "cli", "entrypoint": "run.py"},
            "evaluation": {"evaluator": "eval.py"},
            "surface": [
                {"id": "prompt.main", "kind": "prompt", "path": "prompts/main.md"},
            ],
        }
        result = list_surfaces(json.dumps(manifest))
        assert "prompt.main" in result
        assert "prompts/main.md" in result

    def test_read_file_in_surface(self, tmp_path: Path) -> None:
        (tmp_path / "prompts").mkdir()
        (tmp_path / "prompts" / "main.md").write_text("Hello world")
        manifest = {
            "id": "test",
            "name": "Test",
            "runtime": {"type": "cli", "entrypoint": "run.py"},
            "evaluation": {"evaluator": "eval.py"},
            "surface": [{"id": "prompt.main", "kind": "prompt", "path": "prompts/main.md"}],
        }
        result = read_file(str(tmp_path), "prompts/main.md", json.dumps(manifest))
        assert result == "Hello world"

    def test_read_file_outside_surface(self, tmp_path: Path) -> None:
        manifest = {
            "id": "test",
            "name": "Test",
            "runtime": {"type": "cli", "entrypoint": "run.py"},
            "evaluation": {"evaluator": "eval.py"},
            "surface": [{"id": "prompt.main", "kind": "prompt", "path": "prompts/main.md"}],
        }
        result = read_file(str(tmp_path), "secret.env", json.dumps(manifest))
        assert "Error" in result

    def test_read_directory(self, tmp_path: Path) -> None:
        (tmp_path / "prompts").mkdir()
        (tmp_path / "prompts" / "a.md").write_text("a")
        (tmp_path / "prompts" / "b.md").write_text("b")
        result = read_directory(str(tmp_path), "prompts")
        assert "a.md" in result
        assert "b.md" in result


class TestPatchWriter:
    def test_write_file_in_surface(self, tmp_path: Path) -> None:
        manifest = {
            "id": "test",
            "name": "Test",
            "runtime": {"type": "cli", "entrypoint": "run.py"},
            "evaluation": {"evaluator": "eval.py"},
            "surface": [{"id": "prompt.main", "kind": "prompt", "path": "prompts/main.md"}],
        }
        result = write_file(str(tmp_path), "prompts/main.md", "New content", json.dumps(manifest))
        assert "Written" in result
        assert (tmp_path / "prompts" / "main.md").read_text() == "New content"

    def test_write_file_outside_surface_fails(self, tmp_path: Path) -> None:
        manifest = {
            "id": "test",
            "name": "Test",
            "runtime": {"type": "cli", "entrypoint": "run.py"},
            "evaluation": {"evaluator": "eval.py"},
            "surface": [{"id": "prompt.main", "kind": "prompt", "path": "prompts/main.md"}],
        }
        result = write_file(str(tmp_path), "hack.py", "evil", json.dumps(manifest))
        assert "Error" in result
        assert not (tmp_path / "hack.py").exists()


class TestPatchValidator:
    def test_validate_syntax_valid_json(self, tmp_path: Path) -> None:
        (tmp_path / "config.json").write_text('{"key": "value"}')
        result = validate_syntax(str(tmp_path), "config.json")
        assert "OK" in result

    def test_validate_syntax_invalid_json(self, tmp_path: Path) -> None:
        (tmp_path / "config.json").write_text("{invalid")
        result = validate_syntax(str(tmp_path), "config.json")
        assert "OK" not in result

    def test_diff_summary(self, tmp_path: Path) -> None:
        init_repo(tmp_path)
        (tmp_path / "file.txt").write_text("initial")
        run_git("add", "-A", cwd=tmp_path)
        run_git("commit", "-m", "init", cwd=tmp_path)
        baseline = run_git("rev-parse", "HEAD", cwd=tmp_path)

        (tmp_path / "file.txt").write_text("changed")
        run_git("add", "-A", cwd=tmp_path)
        run_git("commit", "-m", "change", cwd=tmp_path)

        result = diff_summary(str(tmp_path), baseline)
        assert "file.txt" in result
