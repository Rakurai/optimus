"""A platform that records what the loop handed it, loaded through ``manifest.platform``.

The loop and the CLI run it in the test's own process, so its records are read from the class. It
keeps the built-in runner and evaluator children; only the context they were launched with is
recorded.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.evaluation import ExecutionConfig, RunnerOutput
from clo.models.manifest import Manifest


class ContextRecordingAdapter(CLISubprocessAdapter):
    runs: ClassVar[list[tuple[Path, ExecutionConfig]]] = []

    @classmethod
    def reset(cls) -> None:
        cls.runs.clear()

    def run(self, plugin_dir: Path, manifest: Manifest, config: ExecutionConfig) -> RunnerOutput:
        self.runs.append((plugin_dir, config))
        return super().run(plugin_dir, manifest, config)
