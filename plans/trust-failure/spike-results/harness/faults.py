"""A stub gateway that can fail on demand, and a proxy that fails in several ways.

`FaultGateway` answers like `StubGateway` unless a fault is queued. Faults apply only to main
agent-loop requests (those that carry tools), in queue order. A fault with `count: None` repeats
forever. Fault kinds:

- `status`: reply with an HTTP error status, optional headers and an Anthropic error body.
- `stall`: accept the request and send nothing for `seconds`.
- `stall_stream`: send the stream's first event, then nothing for `seconds`.
- `cut_stream`: send the first events and part of a text block, then close the connection.

`DropProxy` stands in for a network that does not refuse politely: it accepts a connection, reads
the request line, and then closes (`drop`) or holds the connection silently (`blackhole`).
"""

from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler
from typing import Any

from harness.stub_gateway import Respond, StubGateway, _sse_events


class FaultGateway(StubGateway):
    def __init__(self, respond: Respond, name: str = "fault") -> None:
        super().__init__(respond, name=name)
        self.queue: list[dict[str, Any]] = []

    def queue_faults(self, *faults: dict[str, Any]) -> None:
        self.queue = [dict(f) for f in faults]

    def _next_fault(self, body: dict[str, Any]) -> dict[str, Any] | None:
        if not body.get("tools") or not self.queue:
            return None
        head = self.queue[0]
        count = head.get("count", 1)
        if count is not None:
            head["count"] = count - 1
            if head["count"] <= 0:
                self.queue.pop(0)
        return head

    def _handle_messages(self, handler: BaseHTTPRequestHandler, body: dict[str, Any]) -> None:
        headers = {k.lower(): v for k, v in handler.headers.items()}
        fault = self._next_fault(body)
        if fault is None:
            super()._handle_messages(handler, body)
            return
        kind = fault["kind"]
        self._record("messages", body, headers, {"fault": kind, **{k: v for k, v in fault.items() if k in ("code", "seconds")}})
        try:
            if kind == "status":
                payload = json.dumps(
                    {
                        "type": "error",
                        "error": {"type": fault.get("error_type", "api_error"), "message": fault.get("message", "scripted failure")},
                    }
                ).encode()
                handler.send_response(fault["code"])
                handler.send_header("content-type", "application/json")
                for key, value in fault.get("headers", {}).items():
                    handler.send_header(key, value)
                handler.send_header("content-length", str(len(payload)))
                handler.end_headers()
                handler.wfile.write(payload)
            elif kind == "stall":
                time.sleep(fault["seconds"])
            elif kind in ("stall_stream", "cut_stream"):
                model = body.get("model", "stub-model")
                events = _sse_events("msg_fault", model, [{"type": "text", "text": "partial answer"}], "end_turn")
                handler.send_response(200)
                handler.send_header("content-type", "text/event-stream")
                handler.send_header("cache-control", "no-cache")
                handler.send_header("connection", "close")
                handler.end_headers()
                limit = 1 if kind == "stall_stream" else 3
                for event, data in events[:limit]:
                    handler.wfile.write(f"event: {event}\ndata: {json.dumps(data)}\n\n".encode())
                handler.wfile.flush()
                if kind == "stall_stream":
                    time.sleep(fault["seconds"])
        except (BrokenPipeError, ConnectionResetError):
            pass
        handler.close_connection = True


class DropProxy:
    """Accepts proxy connections and then drops them or holds them silent."""

    def __init__(self, mode: str) -> None:
        assert mode in ("drop", "blackhole")
        self.mode = mode
        self.attempts: list[tuple[float, str]] = []
        self._stop = threading.Event()
        self._held: list[socket.socket] = []
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(64)
        self._sock.settimeout(0.2)
        self.url = f"http://127.0.0.1:{self._sock.getsockname()[1]}"
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except (TimeoutError, OSError):
                continue
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        conn.settimeout(2)
        try:
            line = conn.recv(4096).split(b"\r\n", 1)[0].decode("latin1")
        except OSError:
            line = "(no request line)"
        self.attempts.append((time.time(), line))
        if self.mode == "drop":
            conn.close()
        else:
            self._held.append(conn)

    def stop(self) -> None:
        self._stop.set()
        for held in self._held:
            held.close()
        self._sock.close()


def dead_port_url() -> str:
    """A proxy address nothing listens on, so connections are refused at the socket."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return f"http://127.0.0.1:{port}"
