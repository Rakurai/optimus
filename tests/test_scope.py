"""Read real records to distinguish evidence from files merely present on disk."""

from pathlib import Path

from loam.models import Adapter, Change, Output, Project, Run, Sample, Submission
from loam.reader import Reader
from loam.storage import write

from clo.evidence import scope_files


def test_files_must_be_present_and_belong_to_the_try(tmp_path: Path) -> None:
    write(tmp_path, Project(name="Experiment", adapter="demo"))
    adapter = Adapter(name="demo", revision="1")
    at = "2026-01-01T00:00:00Z"
    graph = "changes/a/artifact/a.txt"
    write(
        tmp_path,
        Change(
            id="a",
            adapter=adapter,
            accepted_at=at,
            artifact=graph,
            submission=Submission(kind="instruction", source={"instruction": "edit"}),
        ),
    )
    for key in ("r1", "r2"):
        output = f"changes/a/runs/{key}/outputs/image.png"
        (tmp_path / output).parent.mkdir(parents=True)
        (tmp_path / output).write_bytes(b"image")
        write(
            tmp_path,
            Run(
                id=key,
                adapter=adapter,
                accepted_at=at,
                change="a",
                origin="construction" if key == "r1" else "execute",
                requested=1,
                samples=[Sample(id="s" + key, number=1, outcome="completed")],
                outputs=[Output(id="o" + key, sample="s" + key, path=output)],
            ),
        )
    reader = Reader(tmp_path)
    chosen = "changes/a/runs/r1/outputs/image.png"
    assert scope_files(reader, "r1") == [chosen]
    (tmp_path / chosen).unlink()
    assert scope_files(reader, "r1") == []
