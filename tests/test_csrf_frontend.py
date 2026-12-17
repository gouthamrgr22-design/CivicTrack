"""Regression tests for browser CSRF failures.

Root cause covered here: the browser helper trusted whatever
civictrack_csrf value document.cookie listed first, without checking
that the server would receive that same value. Duplicate cookies
(path/domain), a legacy short cookie, or a cookie scoped away from
/api made the X-CSRF-Token header disagree with the cookie seen by
the server (403 "Invalid or missing CSRF token.").
"""

import json
import shutil
import subprocess
import tempfile
import threading
import unittest

from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPCookieProcessor

import core.database as database
import main

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "Secure-Test-Password-2026!"


class CsrfFrontendTests(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = (
            Path(self.temp_directory.name) / "csrf-test.db")
        database.initialize_database()
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), main.CivicTrackHandler)
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        database.DATABASE_PATH = self.original_database_path
        self.temp_directory.cleanup()

    def client(self):
        jar = CookieJar()
        return build_opener(HTTPCookieProcessor(jar)), jar

    def raw(self, opener, method, path, body=None, headers=None):
        try:
            req = Request(self.base_url + path, data=body,
                          headers=headers or {}, method=method)
            with opener.open(req) as response:
                body = response.read() or b"{}"
                try:
                    data = json.loads(body)
                except (ValueError, UnicodeDecodeError):
                    data = {}
                return response.status, data, response.headers
        except HTTPError as error:
            try:
                body = error.read() or b"{}"
                try:
                    data = json.loads(body)
                except (ValueError, UnicodeDecodeError):
                    data = {}
                return error.code, data, error.headers
            finally:
                error.close()

    def test_csrf_initialization_then_registration_cookie_matches_header(self):
        opener, jar = self.client()

        # Browser init flow: GET token endpoint sets the cookie.
        status, data, headers = self.raw(opener, "GET", "/api/auth/csrf")
        self.assertEqual(status, 200)
        token = data["csrf_token"]
        self.assertGreaterEqual(len(token), 32)
        self.assertIn(token, headers.get("Set-Cookie", ""))
        cookie_token = next(
            c.value for c in jar if c.name == "civictrack_csrf")
        self.assertEqual(cookie_token, token)

        # Re-init with cookie present: same token, no rotation.
        status, data2, _ = self.raw(opener, "GET", "/api/auth/csrf")
        self.assertEqual(data2["csrf_token"], token)

        # Registration with matching cookie + header succeeds.
        payload = json.dumps({
            "full_name": "Csrf Tester", "username": "csrf_tester",
            "password": PASSWORD, "confirm_password": PASSWORD,
        }).encode()
        status, result, _ = self.raw(
            opener, "POST", "/api/auth/register", payload,
            {"Content-Type": "application/json", "X-CSRF-Token": token})
        self.assertEqual(status, 201)
        self.assertEqual(result["user"]["username"], "csrf_tester")

    def test_missing_and_mismatched_csrf_rejected_on_register_and_login(self):
        opener, _ = self.client()
        _, data, _ = self.raw(opener, "GET", "/api/auth/csrf")
        token = data["csrf_token"]
        payload = json.dumps({
            "full_name": "Csrf Tester", "username": "csrf_tester2",
            "password": PASSWORD, "confirm_password": PASSWORD,
        }).encode()
        headers = {"Content-Type": "application/json"}

        status, _, _ = self.raw(opener, "POST", "/api/auth/register",
                                payload, headers)
        self.assertEqual(status, 403)

        status, _, _ = self.raw(
            opener, "POST", "/api/auth/register", payload,
            {**headers, "X-CSRF-Token": "0" * 43})
        self.assertEqual(status, 403)

        status, _, _ = self.raw(
            opener, "POST", "/api/auth/login",
            json.dumps({"username": "csrf_tester2",
                        "password": PASSWORD}).encode(), headers)
        self.assertEqual(status, 403)

        # Correct token still works (validation not weakened).
        status, _, _ = self.raw(
            opener, "POST", "/api/auth/register", payload,
            {**headers, "X-CSRF-Token": token})
        self.assertEqual(status, 201)

    def test_static_js_served_no_cache(self):
        opener, _ = self.client()
        for path_ in ("/static/js/csrf.js", "/static/js/auth.js",
                      "/templates/login.html", "/login"):
            status, _, headers = self.raw(opener, "GET", path_)
            self.assertEqual(status, 200, path_)
            self.assertIn("no-cache", headers.get("Cache-Control", ""),
                          path_)

    def test_frontend_contract_no_empty_token_fallback(self):
        csrf_js = (ROOT / "app/static/js/csrf.js").read_text()
        auth_js = (ROOT / "app/static/js/auth.js").read_text()
        # Never silently send an empty CSRF header.
        self.assertNotIn('token || ""', csrf_js)
        self.assertIn("throw new Error", csrf_js)
        # Cookie state re-read on every call (no stale cached token),
        # and an existing cookie is validated against the server.
        self.assertIn("document.cookie", csrf_js)
        self.assertIn("verifiedCookieState", csrf_js)
        self.assertIn("/api/auth/csrf", csrf_js)
        # Registration request carries credentials + CSRF header.
        self.assertIn('credentials: "same-origin"', csrf_js)
        self.assertIn('credentials: "same-origin"', auth_js)
        self.assertIn("csrfHeaders", auth_js)
        # Failed initial CSRF load is surfaced, not swallowed.
        self.assertNotIn(".catch(() => {})", auth_js)

    def test_all_js_callers_use_exported_csrf_api_names(self):
        """Regression: csrfHeader (singular) vs csrfHeaders (plural)."""
        import re

        csrf_js = (ROOT / "app/static/js/csrf.js").read_text()
        export_match = re.search(
            r"window\.CivicTrackCSRF\s*=\s*\{([^}]*)\}", csrf_js)
        self.assertIsNotNone(export_match)
        exported = {
            name.strip().split(":")[0].strip()
            for name in export_match.group(1).split(",") if name.strip()
        }
        self.assertIn("csrfHeaders", exported)
        self.assertIn("getCsrfToken", exported)
        # The unsafe JSON-only fallback must stay removed.
        self.assertNotIn("|| data.csrf_token", csrf_js)

        js_files = sorted((ROOT / "app/static/js").glob("*.js"))
        self.assertTrue(js_files)
        for js_file in js_files:
            source = js_file.read_text()
            # Singular typo must never appear as a call.
            self.assertIsNone(
                re.search(r"\.csrfHeader\(", source),
                f"{js_file.name}: singular csrfHeader( call found")
            for method in re.findall(r"CivicTrackCSRF\.(\w+)", source):
                self.assertIn(
                    method, exported,
                    f"{js_file.name}: uses unexported CivicTrackCSRF.{method}")

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_csrf_helper_behavior_node_harness(self):
        result = subprocess.run(
            ["node", str(ROOT / "tests/csrf_helper_harness.js")],
            capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("ALL PASS", result.stdout)


if __name__ == "__main__":
    unittest.main()
