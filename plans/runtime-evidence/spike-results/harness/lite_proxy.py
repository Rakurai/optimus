"""A counting forward proxy between the CLI and the gateway, enforcing the harness's own ceilings.

The CLI's base URL is this proxy's loopback address. The proxy adds the gateway key on the
upstream side, so the key is never in the CLI's environment or in any request the CLI could echo.
It counts every request it receives, refuses a request whose model is not the authorized alias or
whose path is not under `/v1/messages`, refuses everything after the request ceiling or the
spend ceiling, and records per-request facts (never bodies, never the key). It only forwards;
it does not rewrite a request body or a response body.
"""

from __future__ import annotations

import http.client
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

FORWARD_REQUEST_HEADERS = {"content-type", "anthropic-version", "anthropic-beta", "accept"}
SKIP_RESPONSE_HEADERS = {"transfer-encoding", "connection", "content-length", "keep-alive"}
RECORDED_RESPONSE_HEADERS = (
    "x-litellm-response-cost",
    "x-litellm-model-id",
    "x-litellm-version",
    "x-litellm-model-api-base",
    "x-litellm-key-spend",
)
MAX_BUFFER = 20_000_000


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class SSEUsage:
    """Pulls usage, stop reason and tool names out of a Messages event stream."""

    def __init__(self) -> None:
        self.usage: dict[str, int] = {}
        self.stop_reason: str | None = None
        self.block_types: list[str] = []
        self.tool_names: list[str] = []
        self._tail = b""

    def feed(self, chunk: bytes) -> None:
        data = self._tail + chunk
        *lines, self._tail = data.split(b"\n")
        for line in lines:
            if not line.startswith(b"data:"):
                continue
            try:
                event = json.loads(line[5:].strip())
            except ValueError:
                continue
            kind = event.get("type")
            if kind == "message_start":
                for key, value in (event.get("message", {}).get("usage") or {}).items():
                    if isinstance(value, int):
                        self.usage[key] = max(self.usage.get(key, 0), value)
            elif kind == "message_delta":
                self.stop_reason = (event.get("delta") or {}).get("stop_reason") or self.stop_reason
                for key, value in (event.get("usage") or {}).items():
                    if isinstance(value, int):
                        self.usage[key] = max(self.usage.get(key, 0), value)
            elif kind == "content_block_start":
                block = event.get("content_block") or {}
                self.block_types.append(str(block.get("type")))
                if block.get("type") == "tool_use":
                    self.tool_names.append(str(block.get("name")))


class CountingProxy:
    def __init__(
        self,
        upstream: str,
        key: str,
        alias: str,
        *,
        request_ceiling: int,
        cost_ceiling_usd: float | None = None,
        markers: dict[str, list[str]] | None = None,
    ) -> None:
        parts = urlsplit(upstream)
        self._host = parts.hostname or "127.0.0.1"
        self._port = parts.port or 80
        self._key = key
        self.alias = alias
        self.request_ceiling = request_ceiling
        self.cost_ceiling_usd = cost_ceiling_usd
        self.markers = markers or {}
        self.entries: list[dict[str, Any]] = []
        self.received = 0
        self.in_flight = 0
        self.max_in_flight = 0
        self.ended_by: str | None = None
        self.cost_usd = 0.0
        self.cost_header_seen = False
        self._lock = threading.Lock()
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *_args: Any) -> None:
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("content-length") or 0)
                proxy._handle(self, "POST", self.rfile.read(length))

            def do_GET(self) -> None:  # noqa: N802
                proxy._handle(self, "GET", b"")

        self._server = _Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def count_forwarded(self) -> int:
        return sum(1 for e in self.entries if e.get("forwarded"))

    def _refuse(self, handler: BaseHTTPRequestHandler, status: int, kind: str, text: str) -> None:
        data = json.dumps(
            {"type": "error", "error": {"type": kind, "message": f"harness: {text}"}}
        ).encode()
        handler.send_response(status)
        handler.send_header("content-type", "application/json")
        handler.send_header("content-length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    def _handle(self, handler: BaseHTTPRequestHandler, method: str, raw: bytes) -> None:
        path = handler.path.split("?")[0]
        now = time.time()
        with self._lock:
            self.received += 1
            seq = self.received
            over = seq > self.request_ceiling
            if over and self.ended_by is None:
                self.ended_by = "request_ceiling"
        entry: dict[str, Any] = {
            "seq": seq,
            "t": now,
            "method": method,
            "path": path,
            "req_bytes": len(raw),
            "forwarded": False,
            "refused": None,
            "status": None,
        }
        with self._lock:
            self.entries.append(entry)
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            body = {}
        entry["model"] = body.get("model")
        entry["stream"] = bool(body.get("stream"))
        entry["n_messages"] = len(body.get("messages") or [])
        entry["n_tools"] = len(body.get("tools") or [])
        entry["marker_hits"] = {
            name: sum(raw.decode("utf-8", "replace").count(n) for n in needles)
            for name, needles in self.markers.items()
        }
        if over or self.ended_by is not None:
            entry["refused"] = self.ended_by or "ceiling"
            self._refuse(handler, 400, "invalid_request_error", f"{entry['refused']} reached")
            return
        if method != "POST" or not path.startswith("/v1/messages"):
            entry["refused"] = "path"
            self._refuse(handler, 404, "not_found_error", f"path {path} not authorized")
            return
        if body.get("model") != self.alias:
            entry["refused"] = f"model:{body.get('model')}"
            self._refuse(handler, 400, "invalid_request_error", "model not authorized")
            return
        self._forward(handler, entry, raw)

    def _forward(self, handler: BaseHTTPRequestHandler, entry: dict[str, Any], raw: bytes) -> None:
        headers = {k: v for k, v in handler.headers.items() if k.lower() in FORWARD_REQUEST_HEADERS}
        headers["x-api-key"] = self._key
        headers["authorization"] = f"Bearer {self._key}"
        headers["accept-encoding"] = "identity"
        headers["content-length"] = str(len(raw))
        with self._lock:
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
        entry["forwarded"] = True
        try:
            conn = http.client.HTTPConnection(self._host, self._port, timeout=1500)
            conn.request("POST", handler.path, body=raw, headers=headers)
            response = conn.getresponse()
            entry["t_first_byte"] = time.time()
            entry["status"] = response.status
            entry["response_headers"] = {
                h: response.getheader(h) for h in RECORDED_RESPONSE_HEADERS if response.getheader(h)
            }
            streaming = "event-stream" in (response.getheader("content-type") or "")
            handler.send_response(response.status)
            for name, value in response.getheaders():
                if name.lower() not in SKIP_RESPONSE_HEADERS:
                    handler.send_header(name, value)
            handler.end_headers()
            sse = SSEUsage()
            buffer = bytearray()
            client_gone = False
            while chunk := response.read1(65536):
                if streaming:
                    sse.feed(chunk)
                elif len(buffer) < MAX_BUFFER:
                    buffer.extend(chunk)
                if not client_gone:
                    try:
                        handler.wfile.write(chunk)
                        handler.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        client_gone = True
            entry["client_disconnected_early"] = client_gone
            if streaming:
                entry["usage"] = sse.usage
                entry["stop_reason"] = sse.stop_reason
                entry["block_types"] = sse.block_types
                entry["tool_names"] = sse.tool_names
            else:
                self._record_plain(entry, bytes(buffer))
            conn.close()
        except Exception as exc:  # noqa: BLE001
            entry["forward_error"] = f"{type(exc).__name__}: {exc}"[:300]
            if entry["status"] is None:
                try:
                    self._refuse(handler, 502, "api_error", "gateway unreachable")
                except Exception:  # noqa: BLE001, S110
                    pass
        finally:
            entry["t_end"] = time.time()
            with self._lock:
                self.in_flight -= 1
                cost = (entry.get("response_headers") or {}).get("x-litellm-response-cost")
                if cost is not None:
                    self.cost_header_seen = True
                    try:
                        self.cost_usd += float(cost)
                    except ValueError:
                        pass
                if (
                    self.cost_ceiling_usd is not None
                    and self.cost_usd >= self.cost_ceiling_usd
                    and self.ended_by is None
                ):
                    self.ended_by = "spend_ceiling"

    def _record_plain(self, entry: dict[str, Any], data: bytes) -> None:
        try:
            parsed = json.loads(data)
        except ValueError:
            entry["body_note"] = "non-json body"
            return
        if isinstance(parsed, dict) and parsed.get("type") == "error":
            entry["error"] = json.dumps(parsed.get("error"))[:300]
        elif isinstance(parsed, dict):
            entry["usage"] = {
                k: v for k, v in (parsed.get("usage") or {}).items() if isinstance(v, int)
            }
            entry["stop_reason"] = parsed.get("stop_reason")
            blocks = parsed.get("content") or []
            entry["block_types"] = [str(b.get("type")) for b in blocks]
            entry["tool_names"] = [str(b.get("name")) for b in blocks if b.get("type") == "tool_use"]
        if entry.get("status") and entry["status"] >= 400 and "error" not in entry:
            entry["error"] = data[:300].decode("utf-8", "replace")
