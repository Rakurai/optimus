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
from tests.git_record_support import seed_plugin

cli = CliRunner(mix_stderr=False)

PLATFORM_MODULE = '''\
from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.evaluation import ValidationError


class InstalledPlatform(CLISubprocessAdapter):
    def scaffold_check(self, plugin_dir, manifest, env):
        return [ValidationError(message="the installed platform's own scaffold check ran")]
'''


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
    plugin = seed_plugin(tmp_path / "p")
    manifest_path = plugin.repo / "clo" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["platform"] = "installed"
    manifest_path.write_text(json.dumps(manifest))

    done = _scaffold_check(plugin.repo)
    monkeypatch.delitem(sys.modules, "installed_platform", raising=False)

    assert "the installed platform's own scaffold check ran" in done.stdout


def test_a_required_name_the_environment_lacks_fails_the_scaffold_check_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = seed_plugin(tmp_path / "p")
    manifest_path = plugin.repo / "clo" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["secrets"] = {"required": ["PLUGIN_DECLARED_KEY"]}
    manifest_path.write_text(json.dumps(manifest))
    monkeypatch.delenv("PLUGIN_DECLARED_KEY", raising=False)

    done = _scaffold_check(plugin.repo)

    result = json.loads(done.stdout)
    assert result["valid"] is False
    assert [e.count("PLUGIN_DECLARED_KEY") for e in result["errors"]] == [1]
