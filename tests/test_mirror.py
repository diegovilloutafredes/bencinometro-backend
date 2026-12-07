"""The mirror against a fake CNE served on localhost."""
import gzip
import hashlib
import io
import json
import sys
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import mirror  # noqa: E402

# Spacing, key order and escapes a JSON writer would not reproduce: a snapshot that was parsed and
# written again differs from these bytes.
STATIONS = b'[ {"codigo":"co110101",  "razon_social":"Estaci\\u00f3n \xc3\x91u\xc3\xb1oa"},\n{"codigo":"co110102"} ]'
TOKEN = "token-for-tests"
FETCHED_AT = datetime(2026, 12, 7, 15, 4, 5, tzinfo=timezone.utc)


class FakeCNE(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.server.requests.append(("POST", self.path, dict(self.headers), self.rfile.read(length)))
        self.answer(self.server.login_status, self.server.login_body)

    def do_GET(self):
        self.server.requests.append(("GET", self.path, dict(self.headers), b""))
        body = self.server.stations_body
        if self.server.compress:
            body = gzip.compress(body)
        self.answer(self.server.stations_status, body, compressed=self.server.compress)

    def answer(self, status, body, compressed=False):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        self.wfile.write(body)


class MirrorTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeCNE)
        self.server.requests = []
        self.server.login_status = 200
        self.server.login_body = json.dumps({"token": TOKEN}).encode()
        self.server.stations_status = 200
        self.server.stations_body = STATIONS
        self.server.compress = False
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name)

    def run_mirror(self, email="dev@example.com", password="secret"):
        return mirror.run(self.base_url, email, password, self.out, now=FETCHED_AT)

    def written_files(self):
        return sorted(str(path.relative_to(self.out)) for path in self.out.rglob("*") if path.is_file())

    def assert_refused(self):
        with self.assertRaises(mirror.MirrorError):
            self.run_mirror()
        self.assertEqual(self.written_files(), [])

    # A good answer

    def test_a_good_answer_is_published_byte_for_byte(self):
        self.run_mirror()

        self.assertEqual((self.out / "v4" / "estaciones.json").read_bytes(), STATIONS)

    def test_a_compressed_answer_is_published_as_its_body(self):
        self.server.compress = True

        self.run_mirror()

        self.assertEqual((self.out / "v4" / "estaciones.json").read_bytes(), STATIONS)

    def test_the_status_file_describes_the_snapshot(self):
        self.run_mirror()

        status = json.loads((self.out / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(status, {
            "fetched_at": "2026-12-07T15:04:05Z",
            "stations": 2,
            "bytes": len(STATIONS),
            "sha256": hashlib.sha256(STATIONS).hexdigest(),
        })

    def test_the_stations_request_carries_the_token_the_login_answered(self):
        self.run_mirror()

        method, path, headers, _ = self.server.requests[1]
        self.assertEqual((method, path), ("GET", "/api/v4/estaciones"))
        self.assertEqual(headers["Authorization"], f"Bearer {TOKEN}")

    def test_credentials_reach_the_login_escaped(self):
        self.run_mirror(email="dev+cne@example.com", password="p&ss=w rd/ñ")

        method, path, headers, body = self.server.requests[0]
        self.assertEqual((method, path), ("POST", "/api/login"))
        self.assertEqual(headers["Content-Type"], "application/x-www-form-urlencoded")
        self.assertEqual(body, b"email=dev%2Bcne%40example.com&password=p%26ss%3Dw%20rd%2F%C3%B1")

    # Answers that publish nothing

    def test_a_rejected_login_publishes_nothing(self):
        self.server.login_status = 401
        self.server.login_body = b'{"error":"Unauthorized"}'

        self.assert_refused()
        self.assertEqual(len(self.server.requests), 1)

    def test_a_login_without_a_token_publishes_nothing(self):
        self.server.login_body = b'{"status":"ok"}'

        self.assert_refused()

    def test_a_failed_stations_request_publishes_nothing(self):
        self.server.stations_status = 500

        self.assert_refused()

    def test_a_body_that_is_not_json_publishes_nothing(self):
        self.server.stations_body = b"<html>Bad Gateway</html>"

        self.assert_refused()

    def test_a_status_object_publishes_nothing(self):
        self.server.stations_body = b'{"status":"Token is Invalid"}'

        self.assert_refused()

    def test_a_body_that_is_not_a_list_publishes_nothing(self):
        self.server.stations_body = b"12"

        self.assert_refused()

    def test_an_empty_list_publishes_nothing(self):
        self.server.stations_body = b"[]"

        self.assert_refused()

    def test_a_list_holding_something_other_than_an_object_publishes_nothing(self):
        self.server.stations_body = b'[{"codigo":"co110101"}, "co110102"]'

        self.assert_refused()

    # The command

    def test_a_refused_run_exits_with_an_error_and_keeps_the_last_snapshot(self):
        snapshot = self.out / "v4" / "estaciones.json"
        snapshot.parent.mkdir(parents=True)
        snapshot.write_bytes(b"the last good snapshot")
        self.server.stations_body = b"[]"
        environment = {"CNE_EMAIL": "dev@example.com", "CNE_PASSWORD": "secret"}

        with redirect_stderr(io.StringIO()) as errors:
            code = mirror.main(["--out", str(self.out), "--base-url", self.base_url], environment)

        self.assertEqual(code, 1)
        self.assertIn("empty", errors.getvalue())
        self.assertEqual(snapshot.read_bytes(), b"the last good snapshot")

    def test_a_run_without_credentials_exits_with_an_error_before_any_request(self):
        with redirect_stderr(io.StringIO()) as errors:
            code = mirror.main(["--out", str(self.out), "--base-url", self.base_url], {"CNE_EMAIL": "dev@example.com"})

        self.assertEqual(code, 1)
        self.assertIn("CNE_PASSWORD", errors.getvalue())
        self.assertEqual(self.server.requests, [])

    def test_a_good_run_exits_clean(self):
        environment = {"CNE_EMAIL": "dev@example.com", "CNE_PASSWORD": "secret"}

        with redirect_stdout(io.StringIO()) as output:
            code = mirror.main(["--out", str(self.out), "--base-url", self.base_url], environment)

        self.assertEqual(code, 0)
        self.assertIn("2 stations", output.getvalue())
        self.assertEqual(self.written_files(), ["status.json", "v4/estaciones.json"])


if __name__ == "__main__":
    unittest.main()
