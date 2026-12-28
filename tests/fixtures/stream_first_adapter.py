"""A typed platform whose runner failure description leads with the runner's stderr.

It keeps the built-in runner and evaluator and renders the failure the way
``format_runner_stream`` documents for an adapter's own description: the stream first, cut by that
helper. A credential in the stream that straddles the helper's cut is the case it plays.
"""

from __future__ import annotations

from clo.adapters.base_adapter import format_runner_stream
from clo.adapters.cli_subprocess import CLISubprocessAdapter
from clo.models.evaluation import RunnerOutput


class StreamFirstAdapter(CLISubprocessAdapter):
    def describe_runner_output(self, output: RunnerOutput) -> str:
        return format_runner_stream(output.stderr)
