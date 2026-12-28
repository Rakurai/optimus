"""Start an empty project: the platform's own manifest, committed alone on a checked-out ``main``.

Everything that can refuse runs before the first write, and a failed Git step removes what it made,
so the directory is left as it was. A directory with its own ``.git`` is refused. The commit is built with Git
plumbing, which runs no hook, and carries no CLO trailer: it marks where the project begins and
is not a card.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import git
from pydantic import ValidationError

from clo.adapters.base import BootstrapPlatform, PlatformAdapter
from clo.adapters.base_adapter import BootstrapFailure, platform_call
from clo.core.git_ops import GitError
from clo.core.plugin_context import PluginError
from clo.models.manifest import Manifest

AdapterLoader = Callable[[Manifest], PlatformAdapter]

MANIFEST = "clo/manifest.json"
_BRANCH = "refs/heads/main"
_EXCLUDED = ("clo/output/", ".clo-worktrees/")


@dataclass(frozen=True)
class Started:
    commit: str
    platform: str
    project: str


def _refuse(message: str) -> PluginError:
    return PluginError("START_REFUSED", message)


def _manifest_for(project: str, platform: str, loader: AdapterLoader) -> Manifest:
    adapter = loader(Manifest(id=project, name=project, platform=platform))
    if not isinstance(adapter, BootstrapPlatform):
        raise _refuse(f"The platform '{platform}' does not offer a project bootstrap")
    manifest = platform_call(BootstrapFailure, "bootstrap", None, adapter.bootstrap, project)
    if not isinstance(manifest, Manifest) or manifest.platform != platform:
        raise _refuse(f"The platform '{platform}' did not return a manifest declaring itself")
    try:
        manifest = Manifest.model_validate(manifest.model_dump())
    except ValidationError as e:
        raise _refuse(f"The platform's manifest is invalid: {e}") from e
    loader(manifest)
    if missing := manifest.secrets.missing():
        raise _refuse(f"Missing required environment variables: {', '.join(missing)}")
    return manifest


def start_project(root: Path, platform: str, project: str, loader: AdapterLoader) -> Started:
    """Commit ``platform``'s bootstrap manifest for ``project`` as the only file of ``root``'s main.

    Raises :class:`PluginError` for a refusal, and the adapter, declaration and Git errors of the
    steps it runs. Either way the directory is left as it was.
    """
    if not project.strip() or not platform.strip():
        raise _refuse("The project and platform names must not be blank")
    for existing in (root / ".git", root / "clo"):
        if os.path.lexists(existing):
            raise _refuse(f"{existing} already exists; nothing was changed")
    manifest = _manifest_for(project, platform, loader)

    try:
        repo = git.Repo.init(root, initial_branch="main")
        repo.git.symbolic_ref("HEAD", _BRANCH)
        exclude = root / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        with exclude.open("a") as handle:
            handle.writelines(f"{line}\n" for line in _EXCLUDED)
        (root / "clo").mkdir()
        (root / MANIFEST).write_text(manifest.model_dump_json(indent=2, exclude_none=True) + "\n")
        repo.git.update_index("--add", "--", MANIFEST)
        commit = str(
            repo.git.commit_tree(
                repo.git.write_tree(), "-m", f"Start project {project} on {platform}"
            )
        ).strip()
        repo.git.update_ref(_BRANCH, commit, "")
    except (git.GitCommandError, OSError) as e:
        for made in (root / ".git", root / "clo"):
            shutil.rmtree(made, ignore_errors=True)
        raise GitError(f"Cannot start the project: {e}") from e
    return Started(commit=commit, platform=platform, project=project)
