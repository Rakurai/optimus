"""A minimal installed plugin for project-folder tests.

``install_plugin`` lays down what an installed distribution leaves on ``sys.path``: a module and a
``.dist-info`` with a ``clo.plugins`` entry point named by the plugin id. Nothing is patched, so
discovery reads the metadata the way it reads an installed package's. Every plugin hook other than
``describe`` fails the test that reaches it, which shows that loading calls ``describe`` only.
"""

from __future__ import annotations

import shutil
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

PLUGIN_ID = "minimal"
PLUGIN_REVISION = "1.2.3"
MODULE = "minimal_plugin"

_TEMPLATE = '''\
from clo.models.plugin import DomainDescription


class MinimalPlugin:
    def describe(self):
        return DomainDescription.model_validate(
            {{
                "identity": {{"plugin": "{plugin_id}", "revision": "{revision}"}},
                "artifact": {artifact!r},
                "import_paths": {import_paths!r},
                "surface": [{artifact!r}],
                "row_kinds": [
                    {{
                        "kind_id": "reads-well",
                        "label": "Reads well",
                        "answer_type": "boolean",
                        "source": "vlm",
                        "subject_scope": "output",
                    }}
                ],
            }}
        )

    def guidance(self, role, context):
        raise AssertionError("loading a plugin must call describe() only")

    def check(self, diff, context):
        raise AssertionError("loading a plugin must call describe() only")

    def observe(self, request):
        raise AssertionError("loading a plugin must call describe() only")
'''


def install_plugin(
    site: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    artifact: str = "document.txt",
    import_paths: Sequence[str] | None = ("document.txt",),
) -> None:
    """Install the plugin. ``import_paths=None`` declares none, so a whole directory is taken."""
    selected = None if import_paths is None else list(import_paths)
    source = _TEMPLATE.format(
        plugin_id=PLUGIN_ID, revision=PLUGIN_REVISION, artifact=artifact, import_paths=selected
    )
    site.mkdir(parents=True, exist_ok=True)
    (site / f"{MODULE}.py").write_text(source)
    info = site / f"{MODULE}-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {MODULE}\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text(f"[clo.plugins]\n{PLUGIN_ID} = {MODULE}:MinimalPlugin\n")
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.delitem(sys.modules, MODULE, raising=False)


def uninstall_plugin(site: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shutil.rmtree(site)
    monkeypatch.delitem(sys.modules, MODULE, raising=False)
