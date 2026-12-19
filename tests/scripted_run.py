"""Scripted runs of ``clo optimize`` against a loopback stub gateway (the conversation loop).

The stand-in for the model is :class:`ScriptedModel`, a pure function of the request the stub
gateway receives. It answers the Claude Agent SDK's bundled CLI over the Messages protocol, so a
run drives the real loop, the real SDK conversation and the real file tools with no model call and
no external traffic. Synthetic credentials point the CLI at the stub; an egress trap refuses
anything else; variables a developer's shell may carry (a Bedrock switch, a session marker, a
model override) are set on purpose so a run proves the loop does not inherit them.

Turn protocol the loop must follow, which the model reads: every prompt the loop sends begins with
the line ``CLO-TURN: <kind>`` where ``kind`` is ``opening``, ``check``, ``repair`` or
``evaluation``. The conversation's structured output is one flat object: ``hypothesis`` (string)
and ``stop`` (boolean) after the proposing turns (``opening``, ``check``, ``repair``), ``lesson``
(string) after the ``evaluation`` turn.

The script keeps the semantics of ``tests/git_record_support.py``: ``script[exp_id][i]`` is the
edit the model makes on its i-th proposing turn within that experiment (the last repeats), applied
in the experiment's worktree; ``after_evaluation`` runs when the evaluation turn arrives. A
:class:`ToolWrite` step is made with the built-in ``Read`` and ``Write`` tools instead. An edit may
raise ``KeyboardInterrupt``: the stub delivers it to the main thread as an interrupt, as Ctrl-C
would.
"""

from __future__ import annotations

import _thread
import json
import os
import re
import subprocess
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import patch

from click.testing import Result
from typer.testing import CliRunner

from clo.adapters.registry import load_adapter
from clo.cli.app import app
from tests.git_helpers import add_and_commit
from clo.core.plugin_context import PluginContext
from clo.core.run_loop import RunConfig, RunResult, optimize
from tests.git_record_support import Edit, Plugin, ensure_branch, experiment_branch
from tests.stub_gateway import Block, Body, EgressTrap, Fault, StubGateway

SYNTHETIC_KEY = "stub-key-not-a-secret"
DEFAULT_HYPOTHESIS = "scripted hypothesis"
DEFAULT_LESSON = "scripted lesson"
PROPOSING = ("opening", "check", "repair")

INHERITED = {
    "CLAUDECODE": "1",
    "CLAUDE_CODE_USE_BEDROCK": "1",
    "CLAUDE_CODE_USE_VERTEX": "1",
    "ANTHROPIC_MODEL": "inherited-model",
    "ANTHROPIC_AUTH_TOKEN": "inherited-token",
    "AWS_PROFILE": "inherited-profile",
}
"""What a developer's shell or an enclosing agent session may carry. The loop must not inherit it."""

_TURN = re.compile(r"^CLO-TURN: (\w+)", re.MULTILINE)
_runner = CliRunner(mix_stderr=False)


@dataclass(frozen=True)
class ToolWrite:
    """A proposing step made with the built-in ``Read`` and ``Write`` tools."""

    rel: str
    text: str


@dataclass(frozen=True)
class ToolCall:
    """One tool call. ``{wt}`` in an input value stands for the experiment's worktree."""

    name: str
    input: Mapping[str, str]


@dataclass(frozen=True)
class ToolCalls:
    """A proposing step made of the listed tool calls, one per model request, in order."""

    calls: tuple[ToolCall, ...]


@dataclass(frozen=True)
class ToolResult:
    """What the conversation received for one scripted call: ``is_error`` and the result text."""

    call: ToolCall
    is_error: bool
    text: str


Step = Edit | ToolWrite | ToolCalls
Steps = Mapping[str, list[Step]]


@dataclass(frozen=True)
class Turn:
    """One prompt the loop sent: the experiment, its kind, its text and its place in the
    conversation (1 for the opening turn)."""

    experiment_id: str
    kind: str
    text: str
    ordinal: int


@dataclass
class ScriptedModel:
    repo: Path
    steps: Steps
    after_evaluation: Edit | None = None
    hypotheses: Mapping[str, list[str]] = field(default_factory=dict)
    lessons: Mapping[str, str] = field(default_factory=dict)
    stop_on: frozenset[str] = frozenset()
    never_structured: bool = False
    plain_text: bool = False
    invalid_kinds: frozenset[str] = frozenset()
    cut_at_limit: bool = False
    turns: list[Turn] = field(default_factory=list)
    results: dict[tuple[str, int, int], ToolResult] = field(default_factory=dict)

    def active_worktree(self) -> Path:
        (worktree,) = [
            p
            for p in (self.repo / ".clo-worktrees").iterdir()
            if p.is_dir() and (p / ".git").exists()
        ]
        return worktree

    def respond(self, body: Body, _headers: dict[str, str]) -> tuple[list[Block], str]:
        messages = _messages(body)
        if not body.get("tools"):
            return [{"type": "text", "text": "{}"}], "end_turn"
        prompts = [(i, _prompt_text(m)) for i, m in enumerate(messages) if m["role"] == "user"]
        marked = [(i, t) for i, t in prompts if t is not None and _TURN.search(t)]
        if not marked:
            return [{"type": "text", "text": "no turn"}], "end_turn"
        last_index, text = marked[-1]
        match = _TURN.search(text)
        assert match is not None
        kind = match.group(1)
        worktree = self.active_worktree()
        exp_id = f"exp-{worktree.name.rsplit('-exp-', 1)[1]}"
        proposing = sum(1 for _, t in marked[:-1] if _kind(t) in PROPOSING)
        after = messages[last_index + 1 :]
        if not after:
            self.turns.append(Turn(exp_id, kind, text, len(marked)))
        step = self._step(exp_id, proposing) if kind in PROPOSING else None
        if not after and kind == "evaluation" and self.after_evaluation is not None:
            self._run_edit(self.after_evaluation, worktree)
        stopping = kind == "opening" and exp_id in self.stop_on
        if isinstance(step, ToolCalls):
            self._record(exp_id, len(marked), step, worktree, after)
        in_process = step is not None and not isinstance(step, ToolWrite | ToolCalls)
        if not after and in_process and not stopping:
            assert step is not None and not isinstance(step, ToolWrite | ToolCalls)
            self._run_edit(step, worktree)
        if self.cut_at_limit:
            return [{"type": "text", "text": "Let me think about"}], "max_tokens"
        if self.plain_text:
            return [{"type": "text", "text": "Nothing more to add."}], "end_turn"
        if self.never_structured:
            keep_working: Block = {
                "type": "tool_use",
                "id": f"toolu_stub_{len(messages):04d}",
                "name": "Glob",
                "input": {"pattern": "*"},
            }
            return [keep_working], "tool_use"
        if kind in self.invalid_kinds:
            invalid: Block = {
                "type": "tool_use",
                "id": f"toolu_stub_{len(messages):04d}",
                "name": "StructuredOutput",
                "input": {"hypothesis": 5, "lesson": 5, "stop": "never"},
            }
            return [invalid], "tool_use"
        call = None
        if isinstance(step, ToolWrite):
            call = _tool_call(step, worktree, after)
        elif isinstance(step, ToolCalls) and not stopping:
            call = _scripted_call(step, worktree, after)
        if call is not None:
            return call, "tool_use"
        if _answered(after):
            return [{"type": "text", "text": "done"}], "end_turn"
        reply = self._reply(exp_id, kind, proposing)
        block: Block = {
            "type": "tool_use",
            "id": f"toolu_stub_{len(messages):04d}",
            "name": "StructuredOutput",
            "input": reply,
        }
        return [block], "tool_use"

    def _record(
        self, exp_id: str, ordinal: int, step: ToolCalls, worktree: Path, after: list[Message]
    ) -> None:
        """Remember what each scripted call of this turn returned, once its result arrives."""
        outcomes = _tool_results(after)
        for index, call in enumerate(step.calls):
            outcome = outcomes.get(_call_id(index))
            if outcome is not None:
                is_error, result_text = outcome
                self.results[(exp_id, ordinal, index)] = ToolResult(
                    _resolved(call, worktree), is_error, result_text
                )

    def _step(self, exp_id: str, proposing: int) -> Step:
        steps = self.steps[exp_id]
        return steps[min(proposing, len(steps) - 1)]

    def _reply(self, exp_id: str, kind: str, proposing: int) -> dict[str, object]:
        if kind == "evaluation":
            return {"lesson": self.lessons.get(exp_id, DEFAULT_LESSON)}
        hypotheses = self.hypotheses.get(exp_id) or [DEFAULT_HYPOTHESIS]
        stop = kind == "opening" and exp_id in self.stop_on
        return {"hypothesis": hypotheses[min(proposing, len(hypotheses) - 1)], "stop": stop}

    @staticmethod
    def _run_edit(edit: Edit, worktree: Path) -> None:
        try:
            edit(worktree)
        except KeyboardInterrupt:
            _thread.interrupt_main()


Message = dict[str, object]
CALL_PREFIX = "toolu_stub_call_"


def _call_id(index: int) -> str:
    return f"{CALL_PREFIX}{index}"


def _resolved(call: ToolCall, worktree: Path) -> ToolCall:
    return ToolCall(call.name, {k: v.replace("{wt}", str(worktree)) for k, v in call.input.items()})


def _tool_results(after: list[Message]) -> dict[str, tuple[bool, str]]:
    """``tool_use_id -> (is_error, text)`` for every tool result in the messages."""
    found: dict[str, tuple[bool, str]] = {}
    for message in after:
        content = message["content"]
        if message["role"] != "user" or not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            body = block.get("content", "")
            if isinstance(body, list):
                body = "\n".join(str(b.get("text", "")) for b in body if isinstance(b, dict))
            found[str(block["tool_use_id"])] = (bool(block.get("is_error")), str(body))
    return found


def _scripted_call(step: ToolCalls, worktree: Path, after: list[Message]) -> list[Block] | None:
    """The next call of a :class:`ToolCalls` step, or ``None`` once every call has been made."""
    made = [u for u in _tool_uses(after) if str(u["id"]).startswith(CALL_PREFIX)]
    if len(made) >= len(step.calls):
        return None
    call = _resolved(step.calls[len(made)], worktree)
    return [
        {
            "type": "tool_use",
            "id": _call_id(len(made)),
            "name": call.name,
            "input": dict(call.input),
        }
    ]


def _messages(body: Body) -> list[dict[str, object]]:
    raw = body["messages"]
    assert isinstance(raw, list)
    return raw


def _prompt_text(message: Mapping[str, object]) -> str | None:
    """The loop-authored text of a user message, or ``None`` for a tool result or a reminder."""
    content = message["content"]
    if isinstance(content, str):
        return content
    assert isinstance(content, list)
    if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
        return None
    parts = [
        str(b["text"])
        for b in content
        if isinstance(b, dict)
        and b.get("type") == "text"
        and not str(b["text"]).startswith("<system-reminder>")
    ]
    return "\n".join(parts) if parts else None


def _kind(text: str) -> str:
    match = _TURN.search(text)
    return match.group(1) if match else ""


def _tool_uses(after: list[dict[str, object]]) -> list[dict[str, object]]:
    uses: list[dict[str, object]] = []
    for message in after:
        content = message["content"]
        if message["role"] == "assistant" and isinstance(content, list):
            uses.extend(b for b in content if isinstance(b, dict) and b.get("type") == "tool_use")
    return uses


def _answered(after: list[dict[str, object]]) -> bool:
    return any(use["name"] == "StructuredOutput" for use in _tool_uses(after))


def _tool_call(
    step: ToolWrite, worktree: Path, after: list[dict[str, object]]
) -> list[Block] | None:
    """The next ``Read`` or ``Write`` call of a tool step, or ``None`` once it is done."""
    target = str(worktree / step.rel)
    sequence: list[tuple[str, dict[str, object]]] = []
    if (worktree / step.rel).exists():
        sequence.append(("Read", {"file_path": target}))
    sequence.append(("Write", {"file_path": target, "content": step.text}))
    done = [u for u in _tool_uses(after) if u["name"] in {"Read", "Write"}]
    if len(done) >= len(sequence):
        return None
    name, tool_input = sequence[len(done)]
    return [
        {
            "type": "tool_use",
            "id": f"toolu_stub_{name.lower()}_{len(done)}",
            "name": name,
            "input": tool_input,
        }
    ]


@dataclass
class ScriptedRun:
    """What a scripted run exposes to a test: the turns the loop sent and the raw requests."""

    gateway: StubGateway
    trap: EgressTrap
    model: ScriptedModel

    @property
    def turns(self) -> list[Turn]:
        return self.model.turns

    def tool_results(self, exp_id: str, ordinal: int = 1) -> list[ToolResult]:
        """What the conversation received for each :class:`ToolCalls` call made on the turn with
        this ordinal (1 is the opening turn), in call order."""
        found = {k[2]: v for k, v in self.model.results.items() if k[:2] == (exp_id, ordinal)}
        return [found[i] for i in sorted(found)]

    def turns_of(self, exp_id: str) -> list[Turn]:
        return [t for t in self.model.turns if t.experiment_id == exp_id]

    def kinds(self, exp_id: str) -> list[str]:
        return [t.kind for t in self.turns_of(exp_id)]

    @property
    def conversations(self) -> int:
        return sum(1 for t in self.model.turns if t.ordinal == 1)

    @property
    def requests(self) -> int:
        return len(self.gateway.requests)

    def everything_sent(self) -> str:
        """Every request body the stub received, as text."""
        return "\n".join(json.dumps(r.body) for r in self.gateway.requests)

    def tool_names(self) -> set[str]:
        names: set[str] = set()
        for request in self.gateway.requests:
            tools = request.body.get("tools") or []
            assert isinstance(tools, list)
            names.update(str(t["name"]) for t in tools)
        return names


@contextmanager
def scripted_run(
    plugin: Plugin,
    steps: Steps,
    *,
    after_evaluation: Edit | None = None,
    hypotheses: Mapping[str, list[str]] | None = None,
    lessons: Mapping[str, str] | None = None,
    stop_on: frozenset[str] = frozenset(),
    never_structured: bool = False,
    env: Mapping[str, str] | None = None,
    watchdog_seconds: float = 120,
    fault: Fault | None = None,
    plain_text: bool = False,
    invalid_kinds: frozenset[str] = frozenset(),
    cut_at_limit: bool = False,
) -> Iterator[ScriptedRun]:
    """Point ``clo`` at a stub gateway that plays ``steps``, with the process environment a
    developer's shell may have and the egress trap in place. ``env`` adds variables (for example a
    custom credential variable).

    With ``never_structured`` the model keeps calling a file tool and never returns its structured
    output, so only the SDK turn limit ends it. A watchdog interrupts a run that outlives
    ``watchdog_seconds`` so a defect shows as a failure and not as a hung suite.

    ``fault`` makes the gateway fail main requests instead of answering them (an HTTP status, a
    stall, a stream cut). With ``plain_text`` the model answers every request with plain text and
    never calls the structured-output tool, which the CLI re-prompts without pause. With
    ``invalid_kinds`` the model answers a turn of those kinds with a structured output that fails
    the schema on every call, until the CLI ends the turn with
    ``error_max_structured_output_retries``. With ``cut_at_limit`` every response ends at the
    output token limit."""
    model = ScriptedModel(
        plugin.repo,
        steps,
        after_evaluation,
        hypotheses or {},
        lessons or {},
        stop_on,
        never_structured,
        plain_text,
        invalid_kinds,
        cut_at_limit,
    )
    gateway = StubGateway(model.respond, fault, _thread.interrupt_main)
    trap = EgressTrap()
    gateway.start()
    trap.start()
    settings = {
        **INHERITED,
        "ANTHROPIC_BASE_URL": gateway.url,
        "ANTHROPIC_API_KEY": SYNTHETIC_KEY,
        "HTTPS_PROXY": trap.url,
        "HTTP_PROXY": trap.url,
        "https_proxy": trap.url,
        "http_proxy": trap.url,
        "NO_PROXY": "127.0.0.1,localhost",
        "no_proxy": "127.0.0.1,localhost",
        **(env or {}),
    }
    saved = {key: os.environ.get(key) for key in settings}
    os.environ.update(settings)
    watchdog = threading.Timer(watchdog_seconds, _thread.interrupt_main)
    watchdog.start()
    try:
        yield ScriptedRun(gateway, trap, model)
    finally:
        watchdog.cancel()
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        gateway.stop()
        trap.stop()


def _branch_args(plugin: Plugin, args: tuple[str, ...]) -> list[str]:
    """Rewrite a test's ``--run-id X`` into ``--branch`` on a branch of that name, created from
    ``main`` when missing, and ``--policy F`` into ``--file clo/policy.yaml=F``."""
    out: list[str] = []
    it = iter(args)
    for arg in it:
        if arg == "--run-id":
            out += ["--branch", ensure_branch(plugin, experiment_branch(next(it)))]
        elif arg == "--policy":
            out += ["--file", f"clo/policy.yaml={next(it)}"]
        else:
            out.append(arg)
    return out


def optimize_cli(plugin: Plugin, *args: str) -> Result:
    """``clo optimize`` from the plugin directory, inside a surrounding :func:`scripted_run`."""
    return _runner.invoke(
        app, ["optimize", "--plugin-dir", str(plugin.repo), *_branch_args(plugin, args)]
    )


def configure_optimizer(plugin: Plugin, *lines: str) -> None:
    """Append an ``optimizer:`` section to the plugin's committed policy.

    ``lines`` are the section's entries, for example ``"turn_max_turns: 2"``. Call
    :func:`append_policy` first: the section ends the file.
    """
    policy = plugin.repo / "clo" / "policy.yaml"
    section = "optimizer:\n" + "".join(f"  {line}\n" for line in lines)
    policy.write_text(policy.read_text() + section)
    add_and_commit("configure optimizer", cwd=plugin.repo)


def append_policy(plugin: Plugin, text: str) -> None:
    """Append raw YAML to the committed policy (for example under ``stop_conditions``)."""
    policy = plugin.repo / "clo" / "policy.yaml"
    policy.write_text(policy.read_text() + text)
    add_and_commit("adjust policy", cwd=plugin.repo)


def stderr_error(result: Result) -> dict[str, object]:
    """The one ``CLIError`` object a ``--output json`` command wrote to stderr."""
    errors = [
        json.loads(line)
        for line in result.stderr.splitlines()
        if line.startswith("{") and '"code"' in line
    ]
    assert len(errors) == 1, result.stderr
    return errors[0]


def child_pids() -> set[str]:
    """Process ids of this process's direct children (the SDK starts its CLI as one)."""
    done = subprocess.run(
        ["ps", "-eo", "pid=,ppid=,command="], capture_output=True, text=True, check=False
    )
    found: set[str] = set()
    for line in done.stdout.splitlines():
        pid, _, rest = line.strip().partition(" ")
        parent, _, command = rest.strip().partition(" ")
        if parent == str(os.getpid()) and "_bundled/claude" in command:
            found.add(pid)
    return found


def optimize_api(
    plugin: Plugin,
    run_id: str,
    *,
    instruction: str | None = None,
    experiment: bool = False,
    supplied: dict[str, bytes] | None = None,
) -> RunResult:
    """``optimize`` through the Python API on the conversation loop, inside a surrounding
    :func:`scripted_run`. ``run_id`` names the branch the run works on."""
    branch = ensure_branch(plugin, experiment_branch(run_id))
    ctx = PluginContext.load(plugin.repo, rev=f"refs/heads/{branch}")
    config = RunConfig(
        plugin_ctx=ctx,
        adapter=load_adapter(ctx.manifest, ctx.policy),
        branch=branch,
        instruction=instruction,
        experiment=experiment,
        supplied=supplied or {},
    )
    return optimize(config)
