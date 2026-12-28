"""A platform is found the way an installed one is, and a declaration is checked without being
resolved (#108 revision 2; R1, R2).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from clo.cli.app import app

cli = CliRunner(mix_stderr=False)

PLATFORM_MODULE = '''\
from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.evaluation import ValidationError


class InstalledPlatform(CLISubprocessAdapter):
    def scaffold_check(self, plugin_dir, manifest):
        return [ValidationError(message="the installed platform's own scaffold check ran")]
'''


MANIFEST = {
    "id": "record-plugin",
    "name": "Record Plugin",
    "runtime": {"type": "cli", "entrypoint": "python plugin/run.py"},
    "surface": [{"id": "surfaces", "kind": "yaml_config", "path": "surfaces", "directory": True}],
}

POLICY = (
    "objective:\n  primary_metric: score\n  direction: maximize\n"
    "stop_conditions:\n  max_iterations: 2\n"
)


def _seed_plugin(root: Path) -> Path:
    """A plugin directory of plain files: manifest, policy, one surface, the runner and the evaluator."""
    (root / "surfaces").mkdir(parents=True)
    (root / "surfaces" / "sampler.yaml").write_text("steps: 20\n")
    (root / "plugin").mkdir()
    (root / "plugin" / "run.py").write_text("print('plugin')\n")
    (root / "clo").mkdir()
    (root / "clo" / "manifest.json").write_text(json.dumps(MANIFEST, indent=2))
    (root / "clo" / "policy.yaml").write_text(POLICY)
    (root / "clo" / "runner.py").write_text("print('runner')\n")
    (root / "clo" / "evaluator.py").write_text("print('evaluator')\n")
    return root


def _install_platform(site: Path) -> None:
    """Lay down what an installed distribution leaves on ``sys.path``: its module and a
    ``.dist-info`` with a ``clo.platforms`` entry point. Nothing is patched, so discovery reads
    the metadata the way it reads an installed package's."""
    (site / "installed_platform.py").write_text(PLATFORM_MODULE)
    info = site / "installed_platform-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: installed-platform\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text(
        "[clo.platforms]\ninstalled = installed_platform:InstalledPlatform\n"
    )


def _scaffold_check(repo: Path):  # noqa: ANN202
    return cli.invoke(app, ["scaffold-check", "--plugin-dir", str(repo), "--output", "json"])


def test_a_platform_installed_under_clo_platforms_is_the_one_that_checks_the_scaffold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    site.mkdir()
    _install_platform(site)
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.delitem(sys.modules, "installed_platform", raising=False)
    repo = _seed_plugin(tmp_path / "p")
    manifest_path = repo / "clo" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["platform"] = "installed"
    manifest_path.write_text(json.dumps(manifest))

    done = _scaffold_check(repo)
    monkeypatch.delitem(sys.modules, "installed_platform", raising=False)

    assert "the installed platform's own scaffold check ran" in done.stdout


def test_a_declared_secret_the_environment_lacks_does_not_fail_the_scaffold_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _seed_plugin(tmp_path / "p")
    manifest_path = repo / "clo" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["secrets"] = {"required": ["PLUGIN_DECLARED_KEY"]}
    manifest_path.write_text(json.dumps(manifest))
    monkeypatch.delenv("PLUGIN_DECLARED_KEY", raising=False)

    done = _scaffold_check(repo)

    assert json.loads(done.stdout) == {"valid": True, "errors": []}
