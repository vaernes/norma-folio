import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from norma_folio.folio_server import create_server


class FolioServerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        root = Path(self.directory.name)
        self.source = root / "source.norma.md"
        self.source.write_bytes(
            b"Actor: [@Gateway]\r\n  Kind: system\r\n\r\n"
            b"[REQ-01] Rule: [@Gateway] MUST respond.\r\n"
        )
        self.output = root / "copy.norma.md"
        self.server = create_server(self.source, self.output)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, method, path, body=None, *, token=None, host=None, origin=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        headers = {"Host": host or f"127.0.0.1:{self.server.server_port}"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if origin is not None:
            headers["Origin"] = origin
        if body is not None:
            body = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        result = response.status, response.read(), dict(response.getheaders())
        connection.close()
        return result

    def test_api_requires_token_and_local_host(self):
        status, _, _ = self.request("GET", "/api/state")
        self.assertEqual(status, 403)
        status, _, _ = self.request("GET", "/api/state", token=self.server.token, host="attacker.example")
        self.assertEqual(status, 403)
        status, _, _ = self.request(
            "GET", "/api/state", token=self.server.token, origin="https://attacker.example",
        )
        self.assertEqual(status, 403)
        status, body, headers = self.request("GET", "/api/state", token=self.server.token)
        self.assertEqual(status, 200)
        self.assertIn(b"REQ-01", body)
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_editor_assets_are_served(self):
        for path, content_type, marker in (
            ("/", "text/html; charset=utf-8", b"Norma Folio"),
            ("/app.js", "text/javascript; charset=utf-8", b"Authorization"),
            ("/style.css", "text/css; charset=utf-8", b"font-family"),
        ):
            with self.subTest(path=path):
                status, body, headers = self.request("GET", path)
                self.assertEqual(status, 200)
                self.assertIn(marker, body)
                self.assertEqual(headers["Content-Type"], content_type)

    def test_api_requires_valid_json_and_unambiguous_request_framing(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        connection.putrequest("POST", "/api/edit", skip_host=True)
        connection.putheader("Host", f"127.0.0.1:{self.server.server_port}")
        connection.putheader("Authorization", f"Bearer {self.server.token}")
        connection.putheader("Content-Type", "application/json")
        connection.putheader("Content-Length", "2")
        connection.putheader("Content-Length", "2")
        connection.endheaders(b"{}")
        response = connection.getresponse()
        self.assertEqual(response.status, 400)
        response.read()
        connection.close()

        status, _, _ = self.request(
            "POST", "/api/edit", {"version": "bad"}, token=self.server.token,
            origin="null",
        )
        self.assertEqual(status, 403)

    def test_edit_and_save_are_exclusive_and_detect_stale_versions(self):
        _, body, _ = self.request("GET", "/api/state", token=self.server.token)
        state = json.loads(body)
        index = next(i for i, block in enumerate(state["blocks"]) if block["kind"] == "Rule")
        replacement = state["blocks"][index]["raw"].replace("MUST respond", "MUST respond promptly")
        payload = {"version": state["version"], "index": index, "replacement": replacement}
        status, body, _ = self.request("POST", "/api/edit", payload, token=self.server.token)
        self.assertEqual(status, 200)
        updated = json.loads(body)
        self.assertNotEqual(updated["version"], state["version"])
        status, _, _ = self.request("POST", "/api/edit", payload, token=self.server.token)
        self.assertEqual(status, 409)
        status, _, _ = self.request("POST", "/api/save", {"version": updated["version"]}, token=self.server.token)
        self.assertEqual(status, 200)
        self.assertIn(b"MUST respond promptly", self.output.read_bytes())
        self.assertIn(b"MUST respond.", self.source.read_bytes())
        status, _, _ = self.request("POST", "/api/save", {"version": updated["version"]}, token=self.server.token)
        self.assertEqual(status, 409)

    def test_block_identity_changes_are_rejected(self):
        _, body, _ = self.request("GET", "/api/state", token=self.server.token)
        state = json.loads(body)
        index = next(i for i, block in enumerate(state["blocks"]) if block["kind"] == "Rule")
        payload = {
            "version": state["version"], "index": index,
            "replacement": state["blocks"][index]["raw"].replace("REQ-01", "REQ-02"),
        }
        status, _, _ = self.request("POST", "/api/edit", payload, token=self.server.token)
        self.assertEqual(status, 400)
        self.assertFalse(self.output.exists())

    def test_source_edit_supports_prose_and_detects_stale_versions(self):
        _, body, _ = self.request("GET", "/api/state", token=self.server.token)
        state = json.loads(body)
        original = "".join(block["raw"] for block in state["blocks"])
        replacement = "# Context\r\n\r\n" + original
        payload = {"version": state["version"], "source": replacement}
        status, body, _ = self.request("POST", "/api/source", payload, token=self.server.token)
        self.assertEqual(status, 200)
        updated = json.loads(body)
        self.assertEqual("".join(block["raw"] for block in updated["blocks"]), replacement)
        self.assertNotEqual(updated["version"], state["version"])
        status, _, _ = self.request("POST", "/api/source", payload, token=self.server.token)
        self.assertEqual(status, 409)
        status, _, _ = self.request("POST", "/api/save", {"version": updated["version"]}, token=self.server.token)
        self.assertEqual(status, 200)
        self.assertEqual(self.output.read_bytes(), replacement.encode("utf-8"))
        self.assertEqual(self.source.read_bytes(), original.encode("utf-8"))

    def test_invalid_source_edit_preserves_snapshot(self):
        _, body, _ = self.request("GET", "/api/state", token=self.server.token)
        state = json.loads(body)
        for invalid in ("---\ninvalid: [\n---\n", "\ufeffHello"):
            with self.subTest(invalid=invalid):
                status, _, _ = self.request(
                    "POST", "/api/source", {"version": state["version"], "source": invalid},
                    token=self.server.token,
                )
                self.assertEqual(status, 400)
                _, body, _ = self.request("GET", "/api/state", token=self.server.token)
                self.assertEqual(json.loads(body)["version"], state["version"])


if __name__ == "__main__":
    unittest.main()
