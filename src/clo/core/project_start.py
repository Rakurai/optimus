"""Start an empty project: the platform's own manifest, committed alone on a checked-out ``main``.

Everything that can refuse runs before the first write, so a refusal leaves the directory as it
was. The commit is built with Git plumbing, which runs no hook, and carries no accepted-publication
trailer: it marks where the project begins and is not an accepted result.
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
from clo.core.secrets import check_declarations
from clo.models.manifest import Manifest

AdapterLoader = Callable[[Manifest], PlatformAdapter]

MANIFEST = "clo/manifest.json"
_BRANCH = "refs/heads/main"


class StartError(PluginError):
    pass


@dataclass(frozen=True)
class Started:
    commit: str
    platform: str
    project: str


def _refuse(message: str) -> StartError:
    return StartError("START_REFUSED", message)


def _manifest_for(project: str, platform: str, loader: AdapterLoader) -> Manifest:
    adapter = loader(Manifest(id=project, name=project, platform=platform))
    if not isinstance(adapter, BootstrapPlatform):
        raise _refuse(f"The platform '{platform}' does not offer a project bootstrap")
    manifest = platform_call(BootstrapFailure, "bootstrap", adapter.bootstrap, project)
    if not isinstance(manifest, Manifest):
        raise _refuse(f"The platform '{platform}' did not return a manifest")
    if manifest.platform != platform:
        raise _refuse(
            f"The manifest declares platform '{manifest.platform}', not the selected '{platform}'"
        )
    try:
        manifest = Manifest.model_validate(manifest.model_dump())
    except ValidationError as e:
        raise _refuse(f"The platform's manifest is invalid: {e}") from e
    loader(manifest)
    check_declarations(manifest)
    return manifest


def _refuse_existing(root: Path) -> None:
    if os.path.lexists(root / "clo"):
        raise _refuse(f"{root / 'clo'} already exists; nothing was changed")
    if os.path.lexists(root / ".git"):
        try:
            refs = git.Repo(root).git.for_each_ref()
        except (git.InvalidGitRepositoryError, git.GitCommandError) as e:
            raise GitError(f"Cannot read the repository at {root}: {e}") from e
        if refs:
            raise _refuse(f"{root} already has history; nothing was changed")


def start_project(root: Path, platform: str, project: str, loader: AdapterLoader) -> Started:
    """Commit ``platform``'s bootstrap manifest for ``project`` as the only file of ``root``'s main.

    Raises :class:`StartError` for a refusal, and the adapter, declaration and Git errors of the
    steps it runs; none of them has written anything.
    """
    if not project.strip():
        raise _refuse("The project name is blank")
    if not platform.strip():
        raise _refuse("The platform name is blank")
    _refuse_existing(root)
    manifest = _manifest_for(project, platform, loader)

    had_repository = os.path.lexists(root / ".git")
    try:
        repo = git.Repo(root) if had_repository else git.Repo.init(root, initial_branch="main")
        repo.git.symbolic_ref("HEAD", _BRANCH)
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
        shutil.rmtree(root / "clo", ignore_errors=True)
        if not had_repository:
            shutil.rmtree(root / ".git", ignore_errors=True)
        raise GitError(f"Cannot start the project: {e}") from e
    return Started(commit=commit, platform=platform, project=project)
