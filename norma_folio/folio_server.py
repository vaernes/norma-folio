"""Experimental loopback-only Folio block editor with exclusive save-as."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

from . import folio
from scripts import storage


ASSETS = Path(__file__).resolve().parent / "assets" / "folio"
MAX_REQUEST = 4 * 1024 * 1024
MAX_SOURCE = 2 * 1024 * 1024


class FolioServer(ThreadingHTTPServer):
    def __init__(self, source: Path, output: Path, port: int = 0):
        data = source.read_bytes()
        if len(data) > MAX_SOURCE:
            raise ValueError("Source exceeds the local editor size limit.")
        self.snapshot = folio.SourceSnapshot.from_bytes(source, data)
        self.output = storage.output_location(output)
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        super().__init__(("127.0.0.1", port), FolioHandler)

    def state(self) -> dict[str, object]:
        return {
            "version": hashlib.sha256(self.snapshot.data).hexdigest(),
            "blocks": [
                {"kind": block.kind, "anchor": block.anchor, "raw": block.raw}
                for block in self.snapshot.blocks
            ],
            "diagnostics": [
                {"severity": item.severity, "code": item.code, "line": item.line, "message": item.message}
                for item in self.snapshot.diagnostics
            ],
        }


class FolioHandler(BaseHTTPRequestHandler):
    server: FolioServer

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(5)

    def send_content(self, status: int, data: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status: int, payload: object) -> None:
        self.send_content(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def allowed(self, *, authenticated: bool) -> bool:
        host = f"127.0.0.1:{self.server.server_port}"
        origins = self.headers.get_all("Origin", [])
        if (
            self.headers.get_all("Host", []) != [host]
            or len(origins) > 1
            or (origins and origins[0] != f"http://{host}")
            or self.headers.get("Sec-Fetch-Site") not in {None, "same-origin", "none"}
        ):
            return False
        if not authenticated:
            return True
        authorizations = self.headers.get_all("Authorization", [])
        if len(authorizations) != 1:
            return False
        actual = authorizations[0].encode("utf-8")
        expected = f"Bearer {self.server.token}".encode("ascii")
        return hmac.compare_digest(actual, expected)

    def do_GET(self) -> None:
        if not self.allowed(authenticated=self.path == "/api/state"):
            self.send_json(403, {"error": "Access denied."})
            return
        if self.path == "/api/state":
            with self.server.lock:
                state = self.server.state()
            self.send_json(200, state)
            return
        assets = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/app.js": ("app.js", "text/javascript; charset=utf-8"),
            "/style.css": ("style.css", "text/css; charset=utf-8"),
        }
        asset = assets.get(self.path)
        if asset is None:
            self.send_json(404, {"error": "Not found."})
            return
        try:
            data = (ASSETS / asset[0]).read_bytes()
        except OSError as exc:
            self.send_json(500, {"error": f"Cannot read editor asset: {exc}"})
            return
        self.send_content(200, data, asset[1])

    def do_POST(self) -> None:
        if not self.allowed(authenticated=True):
            self.send_json(403, {"error": "Access denied."})
            return
        if self.path not in {"/api/edit", "/api/source", "/api/save"}:
            self.send_json(404, {"error": "Not found."})
            return
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            self.send_json(415, {"error": "Expected JSON."})
            return
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or self.headers.get("Transfer-Encoding") is not None:
            self.send_json(400, {"error": "Unambiguous request framing is required."})
            return
        try:
            length = int(lengths[0])
        except ValueError:
            self.send_json(400, {"error": "A valid Content-Length is required."})
            return
        if length < 0 or length > MAX_REQUEST:
            self.send_json(413, {"error": "Request exceeds the size limit."})
            return
        try:
            payload = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeError):
            self.send_json(400, {"error": "Invalid JSON."})
            return
        if not isinstance(payload, dict) or not isinstance(payload.get("version"), str):
            self.send_json(400, {"error": "A snapshot version is required."})
            return
        with self.server.lock:
            state = self.server.state()
            if payload["version"] != state["version"]:
                self.send_json(409, {"error": "The snapshot changed; reload before editing."})
                return
            if self.path == "/api/edit":
                index, replacement = payload.get("index"), payload.get("replacement")
                if type(index) is not int or not isinstance(replacement, str):
                    self.send_json(400, {"error": "A block index and replacement text are required."})
                    return
                try:
                    updated = self.server.snapshot.replace_block(index, replacement)
                    if len(updated.data) > MAX_SOURCE:
                        raise ValueError("Edited source exceeds the local editor size limit.")
                except (IndexError, ValueError, UnicodeError) as exc:
                    self.send_json(400, {"error": str(exc)})
                    return
                self.server.snapshot = updated
                self.send_json(200, self.server.state())
                return
            if self.path == "/api/source":
                source = payload.get("source")
                if not isinstance(source, str):
                    self.send_json(400, {"error": "Source text is required."})
                    return
                try:
                    data = source.encode("utf-8")
                    if len(data) > MAX_SOURCE:
                        raise ValueError("Edited source exceeds the local editor size limit.")
                    updated = folio.SourceSnapshot.from_bytes(self.server.snapshot.path, data)
                except (ValueError, UnicodeError, yaml.YAMLError) as exc:
                    self.send_json(400, {"error": f"Cannot parse source: {exc}"})
                    return
                self.server.snapshot = updated
                self.send_json(200, self.server.state())
                return
            try:
                self.server.snapshot.save_new(self.server.output)
            except FileExistsError:
                self.send_json(409, {"error": "The destination or temporary file already exists."})
                return
            except (OSError, ValueError) as exc:
                self.send_json(500, {"error": f"Cannot save the copy: {exc}"})
                return
            self.send_json(200, {"saved": True})


def create_server(source: Path, output: Path, port: int = 0) -> FolioServer:
    return FolioServer(source, output, port)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Local UTF-8 Norma document")
    parser.add_argument("--save-as", required=True, type=Path, help="New output file; never overwritten")
    args = parser.parse_args()
    try:
        server = create_server(args.source, args.save_as)
    except (OSError, ValueError, UnicodeError, yaml.YAMLError) as exc:
        print(f"Cannot start Folio: {exc}", file=sys.stderr)
        return 1
    print(f"Open http://127.0.0.1:{server.server_port}/#{server.token}", flush=True)
    print("Experimental local editor; this is not a classification or clearance check.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
