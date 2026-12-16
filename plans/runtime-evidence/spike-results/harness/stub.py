"""A scripted stub gateway speaking the Anthropic Messages protocol, plus an egress trap.

The gateway answers `POST /v1/messages` (streaming and plain JSON) with whatever the supplied
`respond` callable returns for the parsed request body, and records every request. The egress
trap is a localhost HTTP proxy that refuses and records any CONNECT or absolute-URI request, so
traffic that would leave the machine is blocked and visible.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

Block = dict[str, Any]
Respond = Callable[[dict[str, Any], dict[str, str]], tuple[list[Block], str]]


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class StubGateway:
    """Local Messages-protocol server. `respond(body, headers) -> (content_blocks, stop_reason)`."""

    def __init__(
        self,
        respond: Respond,
        name: str = "frontier",
        log: list[dict[str, Any]] | None = None,
        *,
        ceiling: int | None = None,
        usage: tuple[int, int] = (10, 10),
    ) -> None:
        self._respond = respond
        self.name = name
        self.ceiling = ceiling
        self.usage = usage
        self.main_requests = 0
        self.refused_at_ceiling = 0
        self.first_refusal_t: float | None = None
        self.first_request_t: float | None = None
        self.last_request_t: float | None = None
        self.requests: list[dict[str, Any]] = log if log is not None else []
        self.label = "unlabelled"
        self._lock = threading.Lock()
        self._counter = 0
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args: Any) -> None:
                return

            def _send_json(self, status: int, payload: dict[str, Any]) -> None:
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("content-length", "0"))
                raw = self.rfile.read(length)
                path = self.path.split("?")[0]
                body = json.loads(raw) if raw else {}
                if path == "/__label":
                    gateway.label = body["label"]
                    self._send_json(200, {"ok": True})
                elif path == "/v1/messages":
                    gateway._handle_messages(self, body)
                elif path == "/v1/messages/count_tokens":
                    gateway._record("count_tokens", body, dict(self.headers), None)
                    self._send_json(200, {"input_tokens": 100})
                else:
                    gateway._record(f"unhandled:{path}", body, dict(self.headers), None)
                    self._send_json(404, {"type": "error", "error": {"type": "not_found_error"}})

            def do_GET(self) -> None:  # noqa: N802
                path = self.path.split("?")[0]
                gateway._record(f"unhandled-get:{path}", {}, dict(self.headers), None)
                self._send_json(404, {"type": "error", "error": {"type": "not_found_error"}})

        self._server = _Server(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def _record(
        self, kind: str, body: dict[str, Any], headers: dict[str, str], reply: Any
    ) -> dict[str, Any]:
        with self._lock:
            self._counter += 1
            entry = {
                "seq": len(self.requests) + 1,
                "endpoint": self.name,
                "kind": kind,
                "label": self.label,
                "t": time.time(),
                "headers": {k.lower(): v for k, v in headers.items()},
                "body": body,
                "reply": reply,
            }
            self.requests.append(entry)
            return entry

    def _handle_messages(self, handler: BaseHTTPRequestHandler, body: dict[str, Any]) -> None:
        headers = {k.lower(): v for k, v in handler.headers.items()}
        is_main = bool(body.get("tools"))
        if is_main:
            with self._lock:
                self.main_requests += 1
                now = time.time()
                self.first_request_t = self.first_request_t or now
                self.last_request_t = now
                over = self.ceiling is not None and self.main_requests > self.ceiling
                if over:
                    self.refused_at_ceiling += 1
                    self.first_refusal_t = self.first_refusal_t or now
            if over:
                refusal = {
                    "type": "error",
                    "error": {
                        "type": "invalid_request_error",
                        "message": f"stub request ceiling {self.ceiling} reached",
                    },
                }
                self._record("messages", body, headers, {"refused": "ceiling"})
                data = json.dumps(refusal).encode()
                handler.send_response(400)
                handler.send_header("content-type", "application/json")
                handler.send_header("content-length", str(len(data)))
                handler.end_headers()
                handler.wfile.write(data)
                return
        blocks, stop_reason = self._respond(body, headers)
        self._record("messages", body, headers, {"content": blocks, "stop_reason": stop_reason})
        message_id = f"msg_stub_{self._counter:04d}"
        model = body.get("model", "stub-model")
        if not body.get("stream"):
            payload = {
                "id": message_id,
                "type": "message",
                "role": "assistant",
                "model": model,
                "content": blocks,
                "stop_reason": stop_reason,
                "stop_sequence": None,
                "usage": {"input_tokens": self.usage[0], "output_tokens": self.usage[1]},
            }
            data = json.dumps(payload).encode()
            handler.send_response(200)
            handler.send_header("content-type", "application/json")
            handler.send_header("content-length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
            return
        events = _sse_events(message_id, model, blocks, stop_reason, self.usage)
        handler.send_response(200)
        handler.send_header("content-type", "text/event-stream")
        handler.send_header("cache-control", "no-cache")
        handler.send_header("connection", "close")
        handler.end_headers()
        for event, data in events:
            handler.wfile.write(f"event: {event}\ndata: {json.dumps(data)}\n\n".encode())
        handler.wfile.flush()
        handler.close_connection = True


def _sse_events(
    message_id: str, model: str, blocks: list[Block], stop_reason: str, tokens: tuple[int, int]
) -> list[tuple[str, dict[str, Any]]]:
    usage = {"input_tokens": tokens[0], "output_tokens": 1}
    events: list[tuple[str, dict[str, Any]]] = [
        (
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": message_id,
                    "type": "message",
                    "role": "assistant",
                    "model": model,
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": usage,
                },
            },
        )
    ]
    for index, block in enumerate(blocks):
        if block["type"] == "text":
            start = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": block["text"]}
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
                "usage": {"output_tokens": tokens[1]},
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
            def log_message(self, *_args: Any) -> None:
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
