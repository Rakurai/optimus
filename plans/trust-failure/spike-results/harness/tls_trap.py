"""A loopback proxy that terminates TLS for any CONNECT target with a test certificate authority.

The proxy never opens an upstream connection. For `CONNECT host:port` it answers 200, wraps the
socket in TLS with a leaf certificate for `host` signed by a throwaway test CA, reads one HTTP
request, records it, and answers with a canned reply. If the client refuses the certificate the
handshake error is recorded instead. Whether the client trusts the CA is therefore observable.

The CA and leaf keys exist only in a temporary directory created by the caller.
"""

from __future__ import annotations

import json
import socket
import ssl
import subprocess
import threading
from pathlib import Path
from typing import Any

CA_CONF = """\
[req]
distinguished_name = dn
x509_extensions = v3
prompt = no
[dn]
CN = trust-failure spike test CA
[v3]
basicConstraints = critical,CA:TRUE
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
"""


def _openssl(*args: str, cwd: Path) -> None:
    done = subprocess.run(["openssl", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(f"openssl {' '.join(args)} failed: {done.stderr.strip()}")


class TestCA:
    """A throwaway CA that issues one leaf per hostname."""

    __test__ = False

    def __init__(self, directory: Path) -> None:
        self.dir = directory
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "ca.cnf").write_text(CA_CONF)
        _openssl(
            "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out",
            "ca.pem", "-days", "2", "-config", "ca.cnf", cwd=directory,
        )
        self.pem = directory / "ca.pem"
        self._leaves: dict[str, tuple[Path, Path]] = {}
        self._lock = threading.Lock()

    def leaf(self, host: str) -> tuple[Path, Path]:
        with self._lock:
            if host in self._leaves:
                return self._leaves[host]
            stem = "leaf-" + "".join(c if c.isalnum() else "_" for c in host)
            (self.dir / f"{stem}.cnf").write_text(
                f"subjectAltName = DNS:{host}\nbasicConstraints = CA:FALSE\n"
                "extendedKeyUsage = serverAuth\nkeyUsage = digitalSignature,keyEncipherment\n"
            )
            _openssl(
                "req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{stem}.key", "-out",
                f"{stem}.csr", "-subj", f"/CN={host}", cwd=self.dir,
            )
            _openssl(
                "x509", "-req", "-in", f"{stem}.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
                "-CAcreateserial", "-out", f"{stem}.pem", "-days", "2", "-extfile", f"{stem}.cnf",
                cwd=self.dir,
            )
            self._leaves[host] = (self.dir / f"{stem}.pem", self.dir / f"{stem}.key")
            return self._leaves[host]


def _read_request(stream: ssl.SSLSocket) -> dict[str, Any]:
    buffer = b""
    while b"\r\n\r\n" not in buffer:
        chunk = stream.recv(65536)
        if not chunk:
            break
        buffer += chunk
    head, _, rest = buffer.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    headers = {}
    for line in lines[1:]:
        key, _, value = line.partition(":")
        headers[key.strip().lower()] = value.strip()
    body = rest
    length = int(headers.get("content-length", "0") or 0)
    while len(body) < length:
        chunk = stream.recv(65536)
        if not chunk:
            break
        body += chunk
    return {"request_line": lines[0], "headers": headers, "body": body[:200000]}


class InterceptingProxy:
    """Records every CONNECT, handshake outcome and decrypted request. Contacts nothing upstream."""

    def __init__(self, ca: TestCA, replies: dict[str, tuple[int, str]] | None = None) -> None:
        self.ca = ca
        self.events: list[dict[str, Any]] = []
        self.replies = replies or {}
        self._lock = threading.Lock()
        self._listener = socket.socket()
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(64)
        self.url = f"http://127.0.0.1:{self._listener.getsockname()[1]}"
        self._stop = False
        self._thread = threading.Thread(target=self._accept, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop = True
        try:
            socket.create_connection(self._listener.getsockname(), timeout=1).close()
        except OSError:
            pass
        self._listener.close()

    def mark(self) -> int:
        with self._lock:
            return len(self.events)

    def since(self, mark: int) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.events[mark:])

    def _record(self, event: dict[str, Any]) -> None:
        with self._lock:
            self.events.append(event)

    def _accept(self) -> None:
        while not self._stop:
            try:
                conn, _ = self._listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        conn.settimeout(10)
        try:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(65536)
                if not chunk:
                    return
                data += chunk
            first = data.split(b"\r\n", 1)[0].decode("latin-1")
            method, target, _ = (first.split(" ") + ["", ""])[:3]
            if method != "CONNECT":
                self._record({"kind": "plain-proxy-request", "line": first})
                conn.sendall(b"HTTP/1.1 403 Forbidden\r\ncontent-length: 0\r\n\r\n")
                return
            host, _, port = target.rpartition(":")
            conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            cert, key = self.ca.leaf(host)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)
            try:
                stream = context.wrap_socket(conn, server_side=True)
            except (ssl.SSLError, OSError) as error:
                self._record(
                    {"kind": "tls-handshake-failed", "connect": target, "error": str(error)[:200]}
                )
                return
            request = _read_request(stream)
            status, body = self.replies.get(host, (200, "{}"))
            payload = body.encode()
            stream.sendall(
                f"HTTP/1.1 {status} OK\r\ncontent-type: application/json\r\ncontent-length: "
                f"{len(payload)}\r\nconnection: close\r\n\r\n".encode() + payload
            )
            self._record({"kind": "tls-request", "connect": target, "port": port, **request})
            stream.close()
        except (OSError, ssl.SSLError, ValueError) as error:
            self._record({"kind": "proxy-error", "error": f"{type(error).__name__}: {error}"[:200]})
        finally:
            try:
                conn.close()
            except OSError:
                pass


def jsonable(event: dict[str, Any]) -> dict[str, Any]:
    out = dict(event)
    if isinstance(out.get("body"), bytes):
        out["body"] = out["body"].decode("utf-8", errors="replace")
    return json.loads(json.dumps(out, default=str))
