"""Supplied inputs reach ``execute`` as frozen files, and ``clo run`` refuses what the plugin does
not accept (R5, G2).

The request's ``inputs`` object maps a declared input name to caller source paths. Optimus freezes
the files for the run and passes ``execute`` the declared name mapped to the frozen path: the file
for a ``file`` input and the directory holding the files, each under its base name, for a
``directory`` input. The source paths and the operator's checkout are never passed on.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from clo.models.plugin import (
    DomainDescription,
    ExecutionRequest,
    ExecutionResult,
    Identity,
    InputDeclaration,
)
from tests.plugin_support import (
    RecordingPlugin,
    clo,
    document,
    error,
    make_project,
    manifest,
    project_history,
    ref,
    run,
)


def _description(*, seed_required: bool) -> DomainDescription:
    return DomainDescription(
        identity=Identity(plugin="fake-plugin", revision="r1"),
        surface=["src"],
        row_kinds=[],
        inputs=[
            InputDeclaration(
                name="seed",
                kind="file",
                destination="inputs/seed.txt",
                media_types=["text/plain"],
                required=seed_required,
            ),
            InputDeclaration(
                name="refs",
                kind="directory",
                destination="inputs/refs",
                media_types=["text/plain"],
                required=False,
            ),
        ],
    )


class Taking(RecordingPlugin):
    description = _description(seed_required=False)

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        result = super().execute(request)
        files: dict[str, Any] = {}
        for name, path in request.inputs.items():
            files[name] = (
                {child.name: child.read_bytes() for child in sorted(path.iterdir())}
                if path.is_dir()
                else path.read_bytes()
            )
        self.seen["input_files"] = files
        return result


class RequiringSeed(Taking):
    description = _description(seed_required=True)


def _source(tmp_path: Path, relative: str, data: bytes) -> str:
    path = tmp_path / "sources" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return str(path)


def test_a_file_and_a_directory_input_reach_execute_as_frozen_copies_under_their_names(
    tmp_path: Path,
) -> None:
    project = make_project(tmp_path, ref(Taking))
    request = {
        "inputs": {
            "seed": [_source(tmp_path, "seed.txt", b"seed bytes")],
            "refs": [_source(tmp_path, "a.txt", b"A"), _source(tmp_path, "b.txt", b"B")],
        }
    }

    document(run(project, request))

    executed = Taking.seen["execute"]
    assert set(executed.inputs) == {"seed", "refs"}
    assert Taking.seen["input_files"] == {"seed": b"seed bytes", "refs": {"a.txt": b"A", "b.txt": b"B"}}
    assert executed.inputs["seed"].name == "seed.txt"
    assert executed.inputs["refs"].is_dir()
    for path in executed.inputs.values():
        assert path.is_absolute()
        assert not path.is_relative_to(tmp_path / "sources")
        assert not path.is_relative_to(executed.project_dir)
    assert Taking.seen["observe"].request.inputs == executed.inputs
    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=project, capture_output=True, text=True, check=True
    )
    assert status.stdout == ""


def test_a_run_without_inputs_passes_none(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Taking))

    document(run(project))

    assert Taking.seen["execute"].inputs == {}


def test_an_at_run_takes_its_inputs_from_the_request_never_from_the_checkout(
    tmp_path: Path,
) -> None:
    project, (first, _second) = project_history(
        tmp_path,
        [
            {"clo/manifest.json": manifest(ref(Taking)), "inputs/seed.txt": "committed first"},
            {"inputs/seed.txt": "committed second"},
        ],
    )
    request = {"inputs": {"seed": [_source(tmp_path, "seed.txt", b"from the request")]}}

    document(clo(project, "run", "--at", first, request=request))

    assert Taking.seen["input_files"] == {"seed": b"from the request"}


@pytest.mark.parametrize(
    ("plugin", "inputs", "path", "code"),
    [
        (Taking, {"other": ["seed.txt"]}, "inputs.other", "INPUT_UNDECLARED"),
        (RequiringSeed, {}, "inputs.seed", "FIELD_REQUIRED"),
        (Taking, {"seed": ["seed.txt", "a.txt"]}, "inputs.seed", "FIELD_BOUNDS"),
        (Taking, {"refs": []}, "inputs.refs", "FIELD_BOUNDS"),
        (Taking, {"refs": ["one/x.txt", "two/x.txt"]}, "inputs.refs", "FIELD_COMBINATION"),
    ],
    ids=["undeclared", "required-missing", "file-with-two-paths", "empty-directory", "same-base-name"],
)
def test_an_input_the_description_does_not_accept_is_refused_as_a_field_error_before_execution(
    tmp_path: Path, plugin: type[Taking], inputs: dict[str, list[str]], path: str, code: str
) -> None:
    project = make_project(tmp_path, ref(plugin))
    for relative in ("seed.txt", "a.txt", "one/x.txt", "two/x.txt"):
        _source(tmp_path, relative, b"data")
    supplied = {name: [str(tmp_path / "sources" / p) for p in paths] for name, paths in inputs.items()}

    failure = error(run(project, {"inputs": supplied}), 1)

    assert (failure["code"], failure["category"], failure["stage"]) == (
        "INVALID_REQUEST",
        "refusal",
        "input",
    )
    (field_error,) = failure["details"]["errors"]
    assert (field_error["path"], field_error["code"]) == (path, code)
    assert plugin.calls == ["describe"]


def test_a_source_path_that_does_not_exist_is_refused_as_an_invalid_file(tmp_path: Path) -> None:
    project = make_project(tmp_path, ref(Taking))
    missing = tmp_path / "sources" / "absent.txt"

    failure = error(run(project, {"inputs": {"seed": [str(missing)]}}), 1)

    assert (failure["code"], failure["category"], failure["stage"]) == (
        "INVALID_FILE",
        "refusal",
        "input",
    )
    assert failure["details"] == {"paths": [str(missing)]}
    assert "execute" not in Taking.calls
