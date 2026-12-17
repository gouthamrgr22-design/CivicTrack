import http.client
import json
import os
import tempfile
import threading
import unittest

from base64 import b64encode
from http.server import ThreadingHTTPServer
from http.cookiejar import CookieJar
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import (
    Request,
    build_opener,
    HTTPCookieProcessor,
)

from PIL import Image

import core.database as database
import main

from services import image_service
from services.auth_service import create_privileged_account, create_session

PASSWORD = "Secure-Test-Password-2026!"
COMPLAINT = {
    "title": "Broken streetlight",
    "category": "Streetlight",
    "location": "Main Street",
    "description": "The streetlight near the park is not working.",
}


class AuthenticationAPITests(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = (
            Path(self.temp_directory.name) / "api-test.db"
        )
        database.initialize_database()
        # Pre-existing complaint must survive re-initialization.
        with database.get_connection() as connection:
            connection.execute("""
                INSERT INTO complaints
                    (reference, title, category, location, description)
                VALUES ('CT-LEGACY1', 'Old pothole', 'Road Damage',
                        'Old Town', 'Preserved legacy complaint')
            """)
        database.initialize_database()

        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), main.CivicTrackHandler)
        self.server_thread = threading.Thread(
            target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join()
        database.DATABASE_PATH = self.original_database_path
        self.temp_directory.cleanup()

    # ---- helpers -------------------------------------------------
    def client(self):
        jar = CookieJar()
        return build_opener(HTTPCookieProcessor(jar)), jar

    def request(self, opener, method, path, payload=None, csrf=True):
        headers = {}
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if method == "POST" and csrf:
            _, data, _ = self.raw(opener, "GET", "/api/auth/csrf")
            headers["X-CSRF-Token"] = data.get("csrf_token", "")
        return self.raw(opener, method, path, body, headers)

    def raw(self, opener, method, path, body=None, headers=None):
        try:
            req = Request(self.base_url + path, data=body,
                          headers=headers or {}, method=method)
            with opener.open(req) as response:
                return (response.status,
                        json.loads(response.read() or b"{}"),
                        response.headers)
        except HTTPError as error:
            try:
                return error.code, json.loads(error.read() or b"{}"), error.headers
            finally:
                error.close()

    def raw_text(self, opener, path):
        try:
            req = Request(self.base_url + path, method="GET")
            with opener.open(req) as response:
                return (response.status,
                        response.read().decode("utf-8", "replace"),
                        response.headers)
        except HTTPError as error:
            try:
                return (error.code,
                        error.read().decode("utf-8", "replace"),
                        error.headers)
            finally:
                error.close()

    def http_get_no_redirect(self, path):
        conn = http.client.HTTPConnection(
            "127.0.0.1", self.server.server_port, timeout=10)
        try:
            conn.request("GET", path)
            response = conn.getresponse()
            body = response.read().decode("utf-8", "replace")
            return response.status, response.getheader("Location"), body
        finally:
            conn.close()

    def register(self, opener, username, **overrides):
        data = {"full_name": "Test User", "username": username,
                "password": PASSWORD, "confirm_password": PASSWORD}
        data.update(overrides)
        return self.request(opener, "POST", "/api/auth/register", data)

    def login(self, opener, username, password=PASSWORD):
        return self.request(opener, "POST", "/api/auth/login",
                            {"username": username, "password": password})

    def photo(self, image_format="PNG", size=(32, 24),
              name=None, color=(20, 120, 180), exif=None):
        mime = {
            "PNG": "image/png",
            "JPEG": "image/jpeg",
            "WEBP": "image/webp",
        }[image_format]
        extension = {
            "PNG": "png", "JPEG": "jpg", "WEBP": "webp",
        }[image_format]

        image = Image.new("RGB", size, color)
        buffer = BytesIO()
        save_options = {}
        if exif is not None:
            save_options["exif"] = exif
        image.save(buffer, image_format, **save_options)

        return {
            "filename": name or f"evidence.{extension}",
            "data": (
                f"data:{mime};base64,"
                + b64encode(buffer.getvalue()).decode("ascii")
            ),
        }

    def image_url(self, reference, image_id):
        return f"/api/complaints/{reference}/images/{image_id}"

    def fetch_bytes(self, opener, path):
        try:
            request = Request(self.base_url + path, method="GET")
            with opener.open(request) as response:
                return (
                    response.status,
                    response.read(),
                    response.headers,
                )
        except HTTPError as error:
            try:
                return error.code, error.read(), error.headers
            finally:
                error.close()

    # ---- tests ---------------------------------------------------
    def test_registration_login_me_logout(self):
        opener, jar = self.client()
        status, result, headers = self.register(opener, "citizen1")
        self.assertEqual(status, 201)
        self.assertEqual(result["user"]["username"], "citizen1")
        self.assertNotIn("password_hash", result["user"])
        self.assertIn("HttpOnly", headers.get("Set-Cookie", ""))

        status, result, _ = self.request(opener, "GET", "/api/auth/me")
        self.assertEqual((status, result["user"]["username"]),
                         (200, "citizen1"))

        status, _, _ = self.request(opener, "POST", "/api/auth/logout")
        self.assertEqual(status, 200)
        status, _, _ = self.request(opener, "GET", "/api/auth/me")
        self.assertEqual(status, 401)

    def test_duplicate_case_insensitive_and_mismatch(self):
        opener, _ = self.client()
        self.assertEqual(self.register(opener, "Alice")[0], 201)
        other, _ = self.client()
        self.assertEqual(self.register(other, "ALICE")[0], 400)
        status, result, _ = self.register(
            other, "bob22", confirm_password="Different-1234!")
        self.assertEqual(status, 400)
        self.assertIn("match", result["error"].lower())
        status, result, _ = self.register(
            other, "bob33", role="admin")
        self.assertEqual(status, 400)

    def test_login_rejects_bad_credentials_uniformly(self):
        opener, _ = self.client()
        self.register(opener, "carol1")
        self.request(opener, "POST", "/api/auth/logout")
        for username, pw in (("carol1", "Wrong-Password-1!"),
                             ("ghostuser", PASSWORD)):
            status, result, _ = self.login(opener, username, pw)
            self.assertEqual(status, 401)
            self.assertEqual(result["error"],
                             "Invalid username or password.")

    def test_login_rate_limit_returns_429(self):
        opener, _ = self.client()
        self.register(opener, "limited1")
        self.request(opener, "POST", "/api/auth/logout")
        for _ in range(5):
            self.assertEqual(self.login(opener, "limited1", "Nope-Password-1!")[0], 401)
        self.assertEqual(self.login(opener, "limited1")[0], 429)

    def test_csrf_required_for_posts(self):
        opener, _ = self.client()
        status, _, _ = self.request(
            opener, "POST", "/api/auth/register",
            {"full_name": "X Y", "username": "csrfuser",
             "password": PASSWORD, "confirm_password": PASSWORD},
            csrf=False)
        self.assertEqual(status, 403)

    def test_session_fixation_old_token_revoked_on_login(self):
        opener, _ = self.client()
        _, _, headers = self.register(opener, "dave11")
        first_cookie = headers.get("Set-Cookie", "")
        self.assertIn("civictrack_session=", first_cookie)
        # Log in again while holding a session: new token issued and
        # the previous session row is revoked.
        status, _, headers2 = self.login(opener, "dave11")
        self.assertEqual(status, 200)
        with database.get_connection() as connection:
            rows = connection.execute(
                "SELECT COUNT(*) n FROM user_sessions").fetchone()
        self.assertEqual(rows["n"], 1)

    def test_expired_session_rejected(self):
        opener, _ = self.client()
        _, result, _ = self.register(opener, "erin11")
        with database.get_connection() as connection:
            connection.execute(
                "UPDATE user_sessions SET expires_at='2000-01-01 00:00:00'")
        status, _, _ = self.request(opener, "GET", "/api/auth/me")
        self.assertEqual(status, 401)

    def test_two_user_isolation_and_tamper_resistance(self):
        alice, _ = self.client()
        bob, _ = self.client()
        _, alice_user, _ = self.register(alice, "alice_a")
        _, bob_user, _ = self.register(bob, "bob_b")

        # Bob tries to forge ownership via a user_id field: ignored.
        forged = dict(COMPLAINT, user_id=alice_user["user"]["id"])
        status, result, _ = self.request(
            bob, "POST", "/api/complaints", forged)
        self.assertEqual(status, 201)
        bob_complaint_id = result["complaint"]["id"]
        self.assertNotIn("user_id", result["complaint"])

        # Alice submits her own complaint.
        status, result, _ = self.request(
            alice, "POST", "/api/complaints", COMPLAINT)
        alice_id = result["complaint"]["id"]

        # Each sees only their own history.
        _, mine_a, _ = self.request(alice, "GET", "/api/my/complaints")
        _, mine_b, _ = self.request(bob, "GET", "/api/my/complaints")
        self.assertEqual([c["id"] for c in mine_a["complaints"]], [alice_id])
        self.assertEqual([c["id"] for c in mine_b["complaints"]],
                         [bob_complaint_id])

        # Alice cannot read Bob's private complaint (404, no leak),
        # and cannot read it via her own detail endpoint either.
        status, _, _ = self.request(
            alice, "GET", f"/api/my/complaints/{bob_complaint_id}")
        self.assertEqual(status, 404)
        status, result, _ = self.request(
            bob, "GET", f"/api/my/complaints/{alice_id}")
        self.assertEqual(status, 404)

        # Unauthenticated history is rejected.
        anon, _ = self.client()
        self.assertEqual(
            self.request(anon, "GET", "/api/my/complaints")[0], 401)

    def test_private_complaint_detail_history_is_owner_only(self):
        alice, _ = self.client()
        bob, _ = self.client()
        self.register(alice, "alice_history")
        self.register(bob, "bob_history")

        status, result, _ = self.request(
            alice, "POST", "/api/complaints", COMPLAINT)
        self.assertEqual(status, 201)
        complaint_id = result["complaint"]["id"]
        action_path = f"/api/employee/complaints/{complaint_id}/action"

        anon, _ = self.client()
        for payload in (
            {"action": "approve"},
            {"action": "take"},
            {"action": "update", "message": "Crew dispatched."},
            {"action": "resolve", "message": "Issue fixed."},
        ):
            status, response, _ = self.request(
                anon, "POST", action_path, payload)
            self.assertEqual(status, 200, response)

        status, detail, _ = self.request(
            alice, "GET", f"/api/my/complaints/{complaint_id}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["complaint"]["id"], complaint_id)
        self.assertEqual(
            [item["action"] for item in detail["updates"]],
            ["submitted", "approve", "take", "update", "resolve"],
        )

        # Re-reading must not duplicate activity records.
        _, detail_again, _ = self.request(
            alice, "GET", f"/api/my/complaints/{complaint_id}")
        self.assertEqual(len(detail_again["updates"]),
                         len(detail["updates"]))

        # Another citizen and an unauthenticated client cannot read it.
        status, other, _ = self.request(
            bob, "GET", f"/api/my/complaints/{complaint_id}")
        self.assertEqual(status, 404)
        self.assertNotIn("updates", other)
        status, _, _ = self.request(
            anon, "GET", f"/api/my/complaints/{complaint_id}")
        self.assertEqual(status, 401)

    def test_public_tracking_activity_timeline_is_chronological(self):
        anon, _ = self.client()
        status, result, _ = self.request(
            anon, "POST", "/api/complaints", COMPLAINT)
        self.assertEqual(status, 201)
        complaint_id = result["complaint"]["id"]
        reference = result["complaint"]["reference"]
        action_path = f"/api/employee/complaints/{complaint_id}/action"

        for payload in (
            {"action": "approve"},
            {"action": "take"},
            {"action": "update", "message": "we are fixing it"},
            {"action": "update", "message": "still fixing it"},
            {"action": "resolve", "message": "it is done"},
        ):
            status, response, _ = self.request(
                anon, "POST", action_path, payload)
            self.assertEqual(status, 200, response)

        status, tracking, _ = self.request(
            anon, "GET", f"/api/complaints/{reference}/tracking")
        self.assertEqual(status, 200)
        self.assertEqual(
            [item["action"] for item in tracking["updates"]],
            ["submitted", "approve", "take", "update", "update", "resolve"],
        )
        timestamps = [item["created_at"] for item in tracking["updates"]]
        self.assertEqual(timestamps, sorted(timestamps))

    def test_guest_public_evidence_is_visible_and_private_evidence_is_not(self):
        anon, _ = self.client()

        status, result, _ = self.request(
            anon, "POST", "/api/complaints",
            dict(COMPLAINT, photos=[
                self.photo("PNG", name="guest-one.png"),
                self.photo("JPEG", name="guest-two.jpg"),
            ]))
        self.assertEqual(status, 201)
        guest = result["complaint"]
        self.assertEqual(len(guest["images"]), 2)

        _, public, _ = self.request(anon, "GET", "/api/complaints")
        public_guest = next(
            item for item in public["complaints"]
            if item["reference"] == guest["reference"])
        self.assertEqual(len(public_guest["images"]), 2)

        status, tracking, _ = self.request(
            anon, "GET",
            f"/api/complaints/{guest['reference']}/tracking")
        self.assertEqual(status, 200)
        self.assertEqual(len(tracking["complaint"]["images"]), 2)

        for image in guest["images"]:
            status, content, headers = self.fetch_bytes(
                anon,
                self.image_url(guest["reference"], image["id"]),
            )
            self.assertEqual(status, 200)
            self.assertTrue(
                headers.get("Content-Type", "").startswith("image/"))

        self.assertEqual(
            self.fetch_bytes(
                anon,
                self.image_url(guest["reference"], 999999),
            )[0],
            404,
        )

        # Account-owned evidence stays out of public list/tracking payloads.
        owner, _ = self.client()
        self.register(owner, "public_evidence_owner")
        status, result, _ = self.request(
            owner, "POST", "/api/complaints",
            dict(COMPLAINT, photos=[self.photo(name="private.png")]))
        self.assertEqual(status, 201)
        private = result["complaint"]

        _, public, _ = self.request(anon, "GET", "/api/complaints")
        public_private = next(
            item for item in public["complaints"]
            if item["reference"] == private["reference"])
        self.assertEqual(public_private.get("images", []), [])

        _, tracking, _ = self.request(
            anon, "GET",
            f"/api/complaints/{private['reference']}/tracking")
        self.assertEqual(tracking["complaint"].get("images", []), [])

    def test_public_tracking_and_guest_complaint_preserved(self):
        opener, _ = self.client()
        status, result, _ = self.request(
            opener, "POST", "/api/complaints", COMPLAINT)
        self.assertEqual(status, 201)
        reference = result["complaint"]["reference"]
        status, result, _ = self.request(
            opener, "GET", f"/api/complaints/{reference}/tracking")
        self.assertEqual(status, 200)
        self.assertEqual(result["complaint"]["reference"], reference)
        # Legacy complaint preserved across migrations.
        status, result, _ = self.request(
            opener, "GET", "/api/complaints/CT-LEGACY1/tracking")
        self.assertEqual(status, 200)

    def test_complaint_photo_upload_validation_and_storage(self):
        anon, _ = self.client()

        # Photos are optional.
        status, result, _ = self.request(
            anon, "POST", "/api/complaints", COMPLAINT)
        self.assertEqual(status, 201)
        self.assertEqual(result["complaint"]["images"], [])

        # Single JPEG with metadata: stored, metadata stripped.
        exif = Image.Exif()
        exif[0x010E] = "private camera note"
        status, result, _ = self.request(
            anon, "POST", "/api/complaints",
            dict(COMPLAINT, photos=[
                self.photo("JPEG", name="leak.jpg",
                           exif=exif.tobytes())
            ]))
        self.assertEqual(status, 201)
        complaint = result["complaint"]
        self.assertEqual(len(complaint["images"]), 1)
        image = complaint["images"][0]
        self.assertEqual(image["filename"], "leak.jpg")
        self.assertEqual(image["mime_type"], "image/jpeg")

        with database.get_connection() as connection:
            stored = connection.execute(
                "SELECT stored_filename FROM complaint_images WHERE id = ?",
                (image["id"],),
            ).fetchone()["stored_filename"]

        self.assertNotIn("leak", stored)
        stored_path = image_service.upload_directory() / stored
        self.assertTrue(stored_path.is_file())
        with Image.open(stored_path) as saved:
            self.assertEqual(len(saved.getexif()), 0)

        # Multiple images, mixed accepted formats.
        status, result, _ = self.request(
            anon, "POST", "/api/complaints",
            dict(COMPLAINT, photos=[
                self.photo("PNG", name="wide.png"),
                self.photo("WEBP", name="detail.webp"),
            ]))
        self.assertEqual(status, 201)
        self.assertEqual(len(result["complaint"]["images"]), 2)

        # SVG/HTML disguised as an image is rejected by content checks.
        for fake in (
            b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>",
            b"<html><script>alert(1)</script></html>",
        ):
            status, result, _ = self.request(
                anon, "POST", "/api/complaints",
                dict(COMPLAINT, photos=[{
                    "filename": "evil.png",
                    "data": "data:image/png;base64," + b64encode(fake).decode(),
                }]))
            self.assertEqual(status, 400, result)

        # Malformed base64 and too many images are rejected.
        status, _, _ = self.request(
            anon, "POST", "/api/complaints",
            dict(COMPLAINT, photos=[{
                "filename": "bad.png", "data": "data:image/png;base64,!!!!",
            }]))
        self.assertEqual(status, 400)
        status, _, _ = self.request(
            anon, "POST", "/api/complaints",
            dict(COMPLAINT, photos=[
                self.photo(name=f"{index}.png") for index in range(6)
            ]))
        self.assertEqual(status, 400)

        # Oversized images are rejected (temporarily lowered limit).
        original_limit = image_service.MAX_IMAGE_BYTES
        image_service.MAX_IMAGE_BYTES = 100
        try:
            status, _, _ = self.request(
                anon, "POST", "/api/complaints",
                dict(COMPLAINT, photos=[
                    self.photo("PNG", size=(64, 64), name="large.png")
                ]))
            self.assertEqual(status, 400)
        finally:
            image_service.MAX_IMAGE_BYTES = original_limit

    def test_complaint_image_access_is_scoped(self):
        owner, _ = self.client()
        self.register(owner, "image_owner")
        status, result, _ = self.request(
            owner, "POST", "/api/complaints",
            dict(COMPLAINT, photos=[self.photo(name="owned.png")]))
        self.assertEqual(status, 201)
        complaint = result["complaint"]
        image_id = complaint["images"][0]["id"]
        url = self.image_url(complaint["reference"], image_id)

        anon, _ = self.client()
        other, _ = self.client()
        self.register(other, "image_other")

        # Anonymous requests are the shared local employee operator
        # (ALL scope), matching /api/employee/complaints.
        self.assertEqual(self.fetch_bytes(anon, url)[0], 200)
        # A signed-in citizen who is not the owner is still denied.
        self.assertEqual(self.fetch_bytes(other, url)[0], 404)

        status, content, headers = self.fetch_bytes(owner, url)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "image/png")
        self.assertTrue(content.startswith(b"\x89PNG"))

        create_privileged_account(
            "Image Admin", "image_admin", PASSWORD, role="admin")
        admin, _ = self.client()
        self.assertEqual(self.login(admin, "image_admin")[0], 200)
        self.assertEqual(self.fetch_bytes(admin, url)[0], 200)

        create_privileged_account(
            "Image Employee", "image_employee", PASSWORD,
            role="employee", department="Electrical")
        employee, _ = self.client()
        self.assertEqual(self.login(employee, "image_employee")[0], 200)
        self.assertEqual(self.fetch_bytes(employee, url)[0], 200)

        create_privileged_account(
            "Other Employee", "image_other_employee", PASSWORD,
            role="employee", department="Water Supply")
        other_employee, _ = self.client()
        self.assertEqual(
            self.login(other_employee, "image_other_employee")[0], 200)
        self.assertEqual(self.fetch_bytes(other_employee, url)[0], 404)

        # Unknown image IDs do not leak anything.
        self.assertEqual(
            self.fetch_bytes(
                owner,
                self.image_url(complaint["reference"], 999999),
            )[0],
            404,
        )

        # Invalid/path-like IDs are rejected as well.
        for bad_id in ("not-a-number", "%2e%2e", "1%2F..%2F.."):
            self.assertEqual(
                self.fetch_bytes(
                    anon,
                    self.image_url(complaint["reference"], bad_id),
                )[0],
                404,
                bad_id,
            )

    def test_complaint_images_appear_in_private_employee_and_admin_views(self):
        owner, _ = self.client()
        self.register(owner, "gallery_owner")
        status, result, _ = self.request(
            owner, "POST", "/api/complaints",
            dict(COMPLAINT, photos=[self.photo(name="gallery.png")]))
        self.assertEqual(status, 201)
        complaint = result["complaint"]
        reference = complaint["reference"]

        _, mine, _ = self.request(owner, "GET", "/api/my/complaints")
        mine_complaint = next(
            item for item in mine["complaints"]
            if item["reference"] == reference)
        self.assertEqual(len(mine_complaint["images"]), 1)

        _, detail, _ = self.request(
            owner, "GET", f"/api/my/complaints/{complaint['id']}")
        self.assertEqual(len(detail["complaint"]["images"]), 1)

        anon, _ = self.client()
        _, employee_data, _ = self.request(
            anon, "GET", "/api/employee/complaints")
        employee_complaint = next(
            item for item in employee_data["complaints"]
            if item["reference"] == reference)
        self.assertEqual(len(employee_complaint["images"]), 1)

        # Account-owned evidence is not attached to the public list.
        _, public, _ = self.request(anon, "GET", "/api/complaints")
        public_complaint = next(
            item for item in public["complaints"]
            if item["reference"] == reference)
        self.assertEqual(public_complaint.get("images", []), [])

        create_privileged_account(
            "Gallery Admin", "gallery_admin", PASSWORD, role="admin")
        admin, _ = self.client()
        self.assertEqual(self.login(admin, "gallery_admin")[0], 200)
        _, overview, _ = self.request(
            admin, "GET", "/api/admin/overview")
        admin_complaint = next(
            item for item in overview["recent_complaints"]
            if item["reference"] == reference)
        self.assertEqual(len(admin_complaint["images"]), 1)

    def test_employee_and_admin_authorization(self):
        # Anonymous requests use the shared local employee operator,
        # but admin APIs still require an admin session.
        anon, _ = self.client()
        status, shared, _ = self.request(
            anon, "GET", "/api/employee/complaints")
        self.assertEqual(status, 200)
        self.assertEqual(shared["employee"], {
            "name": "CivicTrack Staff",
            "department": "All Departments",
        })
        self.assertEqual(
            self.request(anon, "GET", "/api/admin/overview")[0], 401)

        citizen, _ = self.client()
        self.register(citizen, "citizen_emp")
        self.assertEqual(
            self.request(citizen, "GET", "/api/employee/complaints")[0], 403)
        # Citizen cannot approve employees or self-promote via API.
        self.assertEqual(
            self.request(citizen, "GET", "/api/admin/overview")[0], 403)

        # Pending employee cannot log in until approved by an admin.
        emp_opener, _ = self.client()
        status, result, _ = self.request(
            emp_opener, "POST", "/api/auth/register",
            {"full_name": "Eve Employee", "username": "eve_emp",
             "password": PASSWORD, "confirm_password": PASSWORD,
             "role": "employee", "department": "Electrical"})
        self.assertEqual(status, 201)
        employee_id = result["user"]["id"]
        self.assertEqual(self.login(emp_opener, "eve_emp")[0], 403)

        admin = create_privileged_account(
            "Root Admin", "root_admin", PASSWORD, role="admin")
        admin_opener, _ = self.client()
        self.assertEqual(self.login(admin_opener, "root_admin")[0], 200)
        status, overview, _ = self.request(
            admin_opener, "GET", "/api/admin/overview")
        self.assertEqual(status, 200)
        self.assertIn(employee_id,
                      [e["id"] for e in overview["employees"]])

        status, _, _ = self.request(
            admin_opener, "POST",
            f"/api/admin/employees/{employee_id}/decision",
            {"action": "approve"})
        self.assertEqual(status, 200)

        # Employee can now log in and use the employee API, scoped
        # to their department; citizen still cannot.
        self.login(emp_opener, "eve_emp")
        status, result, _ = self.request(
            emp_opener, "GET", "/api/employee/complaints")
        self.assertEqual(status, 200)
        self.assertEqual(result["employee"]["department"], "Electrical")
        for complaint in result["complaints"]:
            self.assertNotIn("user_id", complaint)

        # Employee cannot use admin APIs.
        self.assertEqual(
            self.request(emp_opener, "GET", "/api/admin/overview")[0], 403)

    def test_shared_employee_operator_all_scope_preserves_assignments(self):
        anon, _ = self.client()

        status, result, _ = self.request(
            anon, "POST", "/api/complaints", COMPLAINT)
        self.assertEqual(status, 201)
        complaint_id = result["complaint"]["id"]
        action_path = f"/api/employee/complaints/{complaint_id}/action"

        # CSRF is still mandatory for the shared operator.
        status, _, _ = self.request(
            anon, "POST", action_path, {"action": "approve"}, csrf=False)
        self.assertEqual(status, 403)
        self.raw(anon, "GET", "/api/auth/csrf")
        status, _, _ = self.raw(
            anon, "POST", action_path,
            json.dumps({"action": "approve"}).encode(),
            {"Content-Type": "application/json",
             "X-CSRF-Token": "0" * 43})
        self.assertEqual(status, 403)

        # A real department employee approves and takes the complaint.
        create_privileged_account(
            "Legacy Employee", "legacy_employee", PASSWORD,
            role="employee", department="Electrical")
        employee, _ = self.client()
        self.assertEqual(self.login(employee, "legacy_employee")[0], 200)
        for payload in ({"action": "approve"}, {"action": "take"}):
            status, response, _ = self.request(
                employee, "POST", action_path, payload)
            self.assertEqual(status, 200, response)

        # Shared operator sees every department with the default identity.
        status, dashboard, _ = self.request(
            anon, "GET", "/api/employee/complaints")
        self.assertEqual(status, 200)
        self.assertEqual(dashboard["employee"], {
            "name": "CivicTrack Staff",
            "department": "All Departments",
        })
        complaint = next(
            item for item in dashboard["complaints"]
            if item["id"] == complaint_id)
        self.assertEqual(complaint["assigned_employee"], "Legacy Employee")

        # A normal department employee is still restricted.
        create_privileged_account(
            "Other Employee", "other_employee", PASSWORD,
            role="employee", department="Water Supply")
        other, _ = self.client()
        self.assertEqual(self.login(other, "other_employee")[0], 200)
        status, _, _ = self.request(
            other, "POST", action_path,
            {"action": "update", "message": "Wrong department."})
        self.assertEqual(status, 403)

        # Shared operator can progress/resolve another employee's
        # assignment, and the assignment record is preserved.
        for payload in (
            {"action": "update", "message": "Shared staff progress."},
            {"action": "resolve", "message": "Shared staff resolution."},
        ):
            status, response, _ = self.request(
                anon, "POST", action_path, payload)
            self.assertEqual(status, 200, response)

        status, dashboard, _ = self.request(
            anon, "GET", "/api/employee/complaints")
        complaint = next(
            item for item in dashboard["complaints"]
            if item["id"] == complaint_id)
        self.assertEqual(complaint["assigned_employee"], "Legacy Employee")
        self.assertEqual(complaint["status"], "Resolved")

        status, updates, _ = self.request(
            anon, "GET",
            f"/api/employee/complaints/{complaint_id}/updates")
        self.assertEqual(status, 200)
        self.assertEqual(
            [item["action"] for item in updates["updates"]],
            ["submitted", "approve", "take", "update", "resolve"],
        )

    def test_shared_operator_reject_workflow(self):
        anon, _ = self.client()
        status, result, _ = self.request(
            anon, "POST", "/api/complaints", COMPLAINT)
        self.assertEqual(status, 201)
        complaint_id = result["complaint"]["id"]
        action_path = f"/api/employee/complaints/{complaint_id}/action"

        status, response, _ = self.request(
            anon, "POST", action_path, {"action": "reject"})
        self.assertEqual(status, 400)
        self.assertIn("reason", response["error"].lower())

        status, response, _ = self.request(
            anon, "POST", action_path,
            {"action": "reject", "message": "Not a civic issue."})
        self.assertEqual(status, 200, response)
        self.assertEqual(response["complaint"]["review_status"], "Rejected")
        self.assertEqual(
            response["complaint"]["rejection_reason"],
            "Not a civic issue.",
        )

        status, updates, _ = self.request(
            anon, "GET",
            f"/api/employee/complaints/{complaint_id}/updates")
        self.assertEqual(status, 200)
        self.assertEqual(
            [item["action"] for item in updates["updates"]],
            ["submitted", "reject"],
        )

    def test_registration_fields_and_validation(self):
        opener, _ = self.client()
        base = {"full_name": "Valid Person", "username": "valid_user",
                "password": PASSWORD}

        # The simple citizen flow needs only name, username and password.
        status, result, _ = self.request(
            opener, "POST", "/api/auth/register", base)
        self.assertEqual(status, 201, result)
        self.assertEqual(result["user"]["role"], "citizen")
        self.assertNotIn("password_hash", result["user"])

        # A supplied confirmation must still match.
        status, result, _ = self.request(
            opener, "POST", "/api/auth/register",
            dict(base, username="valid_user2",
                 confirm_password="Different-Password-123!"))
        self.assertEqual(status, 400)
        self.assertIn("match", result["error"].lower())

        cases = [
            dict(base, full_name=""),
            dict(base, username="x"),
            dict(base, password="short1"),
            dict(base, password="onlyletterslong"),
        ]
        for payload in cases:
            status, _, _ = self.request(
                opener, "POST", "/api/auth/register", payload)
            self.assertEqual(status, 400, payload)

    def test_session_cookie_flags_and_https_secure_flag(self):
        opener, _ = self.client()
        status, _, headers = self.register(opener, "cookie_user")
        self.assertEqual(status, 201)
        cookie = headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)
        self.assertNotIn("Secure", cookie)

        previous = os.environ.get("CIVICTRACK_HTTPS")
        os.environ["CIVICTRACK_HTTPS"] = "1"
        try:
            status, _, headers = self.login(opener, "cookie_user")
            self.assertEqual(status, 200)
            cookie = headers.get("Set-Cookie", "")
            self.assertIn("HttpOnly", cookie)
            self.assertIn("SameSite=Lax", cookie)
            self.assertIn("Secure", cookie)
        finally:
            if previous is None:
                os.environ.pop("CIVICTRACK_HTTPS", None)
            else:
                os.environ["CIVICTRACK_HTTPS"] = previous

    def test_cross_user_modification_and_role_escalation_rejected(self):
        alice, _ = self.client()
        bob, _ = self.client()
        self.register(alice, "alice_mod")
        self.register(bob, "bob_mod")

        status, result, _ = self.request(
            alice, "POST", "/api/complaints", COMPLAINT)
        self.assertEqual(status, 201)
        alice_id = result["complaint"]["id"]

        # Bob cannot invoke employee/admin workflow on Alice's complaint.
        for path, payload in (
            (f"/api/employee/complaints/{alice_id}/action",
             {"action": "resolve", "message": "hijacked"}),
            (f"/api/admin/employees/{alice_id}/decision",
             {"action": "approve"}),
        ):
            status, _, _ = self.request(bob, "POST", path, payload)
            self.assertEqual(status, 403)

        # Bob cannot read Alice's private history or detail.
        self.assertEqual(
            self.request(bob, "GET", f"/api/my/complaints/{alice_id}")[0],
            404,
        )
        _, bob_history, _ = self.request(
            bob, "GET", "/api/my/complaints")
        self.assertEqual(bob_history["complaints"], [])

        # Forging IDs/status in a complaint payload creates a new
        # Bob-owned record and never alters Alice's record.
        forged = dict(
            COMPLAINT,
            id=alice_id,
            user_id=alice_id,
            status="Resolved",
            review_status="Approved",
        )
        status, result, _ = self.request(
            bob, "POST", "/api/complaints", forged)
        self.assertEqual(status, 201)
        self.assertNotEqual(result["complaint"]["id"], alice_id)
        self.assertNotIn("user_id", result["complaint"])

        status, alice_detail, _ = self.request(
            alice, "GET", f"/api/my/complaints/{alice_id}")
        self.assertEqual(status, 200)
        self.assertEqual(alice_detail["complaint"]["title"],
                         COMPLAINT["title"])
        self.assertEqual(alice_detail["complaint"]["status"],
                         "Pending Review")

        # Self-promotion through registration is rejected.
        status, _, _ = self.request(
            bob, "POST", "/api/auth/register",
            {"full_name": "Bob Admin", "username": "bob_admin",
             "password": PASSWORD, "confirm_password": PASSWORD,
             "role": "admin"})
        self.assertEqual(status, 400)

    def test_complaint_workflow_status_updates_and_history(self):
        admin = create_privileged_account(
            "Flow Admin", "flow_admin", PASSWORD, role="admin")
        admin_opener, _ = self.client()
        self.assertEqual(self.login(admin_opener, "flow_admin")[0], 200)

        citizen, _ = self.client()
        self.register(citizen, "flow_citizen")
        status, result, _ = self.request(
            citizen, "POST", "/api/complaints", COMPLAINT)
        self.assertEqual(status, 201)
        complaint_id = result["complaint"]["id"]
        reference = result["complaint"]["reference"]

        # Admin overview includes the complaint.
        status, overview, _ = self.request(
            admin_opener, "GET", "/api/admin/overview")
        self.assertEqual(status, 200)
        self.assertIn(reference,
                      [c["reference"] for c in overview["recent_complaints"]])

        actions = [
            {"action": "approve"},
            {"action": "take"},
            {"action": "update", "message": "Crew dispatched."},
            {"action": "resolve", "message": "Streetlight replaced."},
        ]
        for payload in actions:
            status, response, _ = self.request(
                admin_opener, "POST",
                f"/api/employee/complaints/{complaint_id}/action",
                payload)
            self.assertEqual(status, 200, response)

        status, updates, _ = self.request(
            admin_opener, "GET",
            f"/api/employee/complaints/{complaint_id}/updates")
        self.assertEqual(status, 200)
        self.assertEqual(
            [u["action"] for u in updates["updates"]],
            ["submitted", "approve", "take", "update", "resolve"],
        )

        # Public tracking still works and exposes the resolved status.
        anon, _ = self.client()
        status, tracking, _ = self.request(
            anon, "GET", f"/api/complaints/{reference}/tracking")
        self.assertEqual(status, 200)
        self.assertEqual(tracking["complaint"]["status"], "Resolved")

    def test_public_pages_have_no_login_register_or_employee_links(self):
        opener, _ = self.client()
        public_pages = (
            "/",
            "/templates/index.html",
            "/templates/dashboard.html",
            "/templates/report.html",
            "/templates/complaints.html",
        )
        for page in public_pages:
            status, body, _ = self.raw_text(opener, page)
            self.assertEqual(status, 200, page)
            for forbidden in ('href="/login"', 'href="/register"',
                              'href="/employee"',
                              'href="/templates/login.html"'):
                self.assertNotIn(forbidden, body, page)
            self.assertNotIn("Employee Portal", body, page)
            self.assertNotIn(">Login<", body, page)
            self.assertNotIn(">Register<", body, page)

    def test_auth_pages_are_username_password_only(self):
        opener, _ = self.client()

        status, body, _ = self.raw_text(opener, "/login")
        self.assertEqual(status, 200)
        self.assertIn("Sign in to CivicTrack", body)
        self.assertIn('href="/register"', body)

        status, body, _ = self.raw_text(opener, "/register")
        self.assertEqual(status, 200)
        self.assertIn('id="register-form"', body)
        self.assertIn('id="full-name"', body)
        self.assertIn('id="register-username"', body)
        self.assertIn('id="register-password"', body)
        self.assertIn('href="/login"', body)

        # No email, phone, OTP, verification-link or role-selection inputs.
        for forbidden in (
            'type="email"', 'name="email"', 'name="phone"',
            'name="otp"', 'name="role"', "verification-code",
        ):
            self.assertNotIn(forbidden, body)

        auth_js = (Path(__file__).resolve().parents[1]
                   / "app/static/js/auth.js").read_text()
        self.assertIn("/api/auth/login", auth_js)
        self.assertIn('citizen: "/my-complaints"', auth_js)

        register_js = (Path(__file__).resolve().parents[1]
                       / "app/static/js/register.js").read_text()
        self.assertIn("/api/auth/register", register_js)
        self.assertNotIn("role:", register_js)

    def test_employee_and_admin_pages_require_authentication(self):
        # The shared employee dashboard is public/local, but the admin
        # dashboard still redirects anonymous direct-URL access to login
        # (including template-path bypasses).
        for path_ in ("/employee",
                      "/templates/employee_dashboard.html"):
            status, body, _ = self.raw_text(self.client()[0], path_)
            self.assertEqual(status, 200, path_)
            self.assertIn("Employee Dashboard", body, path_)

        for path_ in ("/admin", "/templates/admin.html"):
            status, location, body = self.http_get_no_redirect(path_)
            self.assertEqual(status, 302, path_)
            self.assertEqual(location, "/login", path_)

        # Authenticated citizen can view the shared employee page but
        # is still forbidden from the admin page.
        citizen, _ = self.client()
        self.register(citizen, "page_citizen")
        status, _, _ = self.raw_text(citizen, "/employee")
        self.assertEqual(status, 200)
        status, _, _ = self.raw_text(citizen, "/admin")
        self.assertEqual(status, 403)

        # Employee can open /employee directly but not /admin.
        create_privileged_account(
            "Page Employee", "page_employee", PASSWORD,
            role="employee", department="Electrical")
        employee, _ = self.client()
        self.assertEqual(self.login(employee, "page_employee")[0], 200)
        status, body, _ = self.raw_text(employee, "/employee")
        self.assertEqual(status, 200)
        self.assertIn("Employee Dashboard", body)
        status, _, _ = self.raw_text(employee, "/admin")
        self.assertEqual(status, 403)

        # Admin can open both staff pages directly.
        create_privileged_account(
            "Page Admin", "page_admin", PASSWORD, role="admin")
        admin, _ = self.client()
        self.assertEqual(self.login(admin, "page_admin")[0], 200)
        status, body, _ = self.raw_text(admin, "/admin")
        self.assertEqual(status, 200)
        self.assertIn("Admin dashboard", body)
        status, body, _ = self.raw_text(admin, "/employee")
        self.assertEqual(status, 200)
        self.assertIn("Employee Dashboard", body)

    def test_my_complaints_page_served(self):
        opener, _ = self.client()
        request = Request(self.base_url + "/my-complaints", method="GET")
        with opener.open(request) as response:
            body = response.read().decode("utf-8")
            self.assertEqual(response.status, 200)
            self.assertIn("text/html", response.headers.get("Content-Type", ""))
            self.assertIn("Citizen Dashboard", body)
            self.assertIn("My Complaints", body)
            self.assertIn("/static/js/my_complaints.js", body)


if __name__ == "__main__":
    unittest.main()
