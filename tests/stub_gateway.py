"""A loopback stub of the Anthropic Messages gateway, and an egress trap.

The Claude Agent SDK's bundled CLI is pointed at :class:`StubGateway` through ``ANTHROPIC_BASE_URL``
with a synthetic credential, so a test makes no model call and no external request. The gateway
answers ``POST /v1/messages`` (streaming or plain) with whatever the supplied ``respond`` callable
returns for the parsed request, and records every request it forwards to that callable.
:class:`EgressTrap` is a localhost HTTP proxy that refuses and records anything sent to it, so
traffic that would leave the machine is blocked and visible.

Adapted from the research harness in ``plans/conversation/spike-results/harness/stub_gateway.py`` at merge commit ``51e29d8``.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

Block = dict[str, object]
Body = dict[str, object]
Respond = Callable[[Body, dict[str, str]], tuple[list[Block], str]]


@dataclass(frozen=True)
class RecordedRequest:
    """One request the gateway answered: its parsed body and lower-cased headers."""

    path: str
    body: Body
    headers: dict[str, str]


@dataclass(frozen=True)
class Fault:
    """A failure the gateway injects instead of answering a main agent-loop request (one that
    carries tools). ``status`` answers with an HTTP error (and ``retry_after`` seconds in the
    header), ``stall`` holds the request for ``seconds`` without sending a byte, ``cut`` starts
    the reply and drops the connection mid-text. The fault applies to every such request after
    the first ``after_requests`` healthy ones."""

    kind: Literal["status", "stall", "cut"]
    status: int = 400
    retry_after: int | None = None
    seconds: float = 120
    after_requests: int = 0


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class StubGateway:
    """A local Messages-protocol server. ``respond(body, headers)`` returns the reply's content
    blocks and its ``stop_reason``."""

    def __init__(
        self,
        respond: Respond,
        fault: Fault | None = None,
        on_error: Callable[[], None] | None = None,
    ) -> None:
        self._respond = respond
        self._on_error = on_error
        self._fault = fault
        self._main_requests = 0
        self._released = threading.Event()
        self.requests: list[RecordedRequest] = []
        self.unhandled: list[str] = []
        self.errors: list[str] = []
        self._lock = threading.Lock()
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args: object) -> None:
                return

            def _send_json(self, status: int, payload: dict[str, object]) -> None:
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:
                length = int(self.headers.get("content-length", "0"))
                raw = self.rfile.read(length)
                path = self.path.split("?")[0]
                body: Body = json.loads(raw) if raw else {}
                headers = {k.lower(): v for k, v in self.headers.items()}
                if path == "/v1/messages":
                    gateway._handle_messages(self, body, headers)
                elif path == "/v1/messages/count_tokens":
                    self._send_json(200, {"input_tokens": 100})
                else:
                    gateway.unhandled.append(f"POST {path}")
                    self._send_json(404, {"type": "error", "error": {"type": "not_found_error"}})

            def do_GET(self) -> None:
                gateway.unhandled.append(f"GET {self.path.split('?')[0]}")
                self._send_json(404, {"type": "error", "error": {"type": "not_found_error"}})

        self._server = _Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._released.set()
        self._server.shutdown()
        self._server.server_close()

    def _inject(
        self, handler: BaseHTTPRequestHandler, body: Body, headers: dict[str, str]
    ) -> bool:
        """Apply the configured fault to this request. ``True`` when the request was consumed."""
        fault = self._fault
        if fault is None or not body.get("tools"):
            return False
        with self._lock:
            self._main_requests += 1
            seen = self._main_requests
            if seen <= fault.after_requests:
                return False
            self.requests.append(RecordedRequest("/v1/messages", body, headers))
        handler.close_connection = True
        if fault.kind == "stall":
            self._released.wait(fault.seconds)
            return True
        if fault.kind == "status":
            data = json.dumps(
                {"type": "error", "error": {"type": "stub_fault", "message": "stub fault"}}
            ).encode()
            handler.send_response(fault.status)
            handler.send_header("content-type", "application/json")
            if fault.retry_after is not None:
                handler.send_header("retry-after", str(fault.retry_after))
            handler.send_header("content-length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
            return True
        model = str(body.get("model", "stub-model"))
        blocks: list[Block] = [{"type": "text", "text": "partial reply that never finishes"}]
        events = _sse_events("msg_stub_cut", model, blocks, "end_turn")[:4]
        handler.send_response(200)
        if body.get("stream"):
            handler.send_header("content-type", "text/event-stream")
            handler.end_headers()
            for event, data_ in events:
                handler.wfile.write(f"event: {event}\ndata: {json.dumps(data_)}\n\n".encode())
        else:
            handler.send_header("content-type", "application/json")
            handler.send_header("content-length", "100000")
            handler.end_headers()
            handler.wfile.write(b'{"id": "msg_stub_cut", "type": "mess')
        handler.wfile.flush()
        return True

    def _handle_messages(
        self, handler: BaseHTTPRequestHandler, body: Body, headers: dict[str, str]
    ) -> None:
        if self._inject(handler, body, headers):
            return
        try:
            blocks, stop_reason = self._respond(body, headers)
        except Exception as exc:
            self.errors.append(f"{type(exc).__name__}: {exc}")
            if self._on_error is not None:
                self._on_error()
            data = json.dumps(
                {"type": "error", "error": {"type": "invalid_request_error", "message": str(exc)}}
            ).encode()
            handler.send_response(400)
            handler.send_header("content-type", "application/json")
            handler.send_header("content-length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
            return
        with self._lock:
            self.requests.append(RecordedRequest("/v1/messages", body, headers))
            message_id = f"msg_stub_{len(self.requests):04d}"
        model = str(body.get("model", "stub-model"))
        if not body.get("stream"):
            payload = {
                "id": message_id,
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": blocks,
                "stop_reason": stop_reason,
                "stop_sequence": None,
                "usage": {"input_tokens": 10, "output_tokens": 10},
            }
            data = json.dumps(payload).encode()
            handler.send_response(200)
            handler.send_header("content-type", "application/json")
            handler.send_header("content-length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
            return
        handler.send_response(200)
        handler.send_header("content-type", "text/event-stream")
        handler.send_header("cache-control", "no-cache")
        handler.send_header("connection", "close")
        handler.end_headers()
        for event, data_ in _sse_events(message_id, model, blocks, stop_reason):
            handler.wfile.write(f"event: {event}\ndata: {json.dumps(data_)}\n\n".encode())
        handler.wfile.flush()
        handler.close_connection = True


def _sse_events(
    message_id: str, model: str, blocks: list[Block], stop_reason: str
) -> list[tuple[str, dict[str, object]]]:
    usage = {"input_tokens": 10, "output_tokens": 1}
    message = {
        "id": message_id,
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": usage,
    }
    events: list[tuple[str, dict[str, object]]] = [
        ("message_start", {"type": "message_start", "message": message})
    ]
    for index, block in enumerate(blocks):
        if block["type"] == "text":
            start: dict[str, object] = {"type": "text", "text": ""}
            delta: dict[str, object] = {"type": "text_delta", "text": block["text"]}
        else:
            start = {"type": "tool_use", "id": block["id"], "name": block["name"], "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
        events.append(
            (
                "content_block_start",
                {"type": "content_block_start", "index": index, "content_block": start},
            )
        )
        events.append(
            ("content_block_delta", {"type": "content_block_delta", "index": index, "delta": delta})
        )
        events.append(("content_block_stop", {"type": "content_block_stop", "index": index}))
    events.append(
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": {"output_tokens": 10},
            },
        )
    )
    events.append(("message_stop", {"type": "message_stop"}))
    return events


class EgressTrap:
    """A localhost proxy that refuses every request and records what was attempted."""

    def __init__(self) -> None:
        self.attempts: list[str] = []
        trap = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: object) -> None:
                return

            def _refuse(self) -> None:
                trap.attempts.append(f"{self.command} {self.path}")
                self.send_response(403)
                self.send_header("content-length", "0")
                self.end_headers()

            do_CONNECT = do_GET = do_POST = do_PUT = do_HEAD = _refuse  # noqa: N815

        self._server = _Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
