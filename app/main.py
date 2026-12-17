
"""
CivicTrack V4 - Main HTTP Server

Citizen website:
    GET  /

Health check:
    GET  /health

Staff authentication:
    POST /api/auth/login
    GET  /api/auth/me
    POST /api/auth/logout
    POST /api/auth/register

Citizen complaint APIs:
    GET  /api/complaints
    POST /api/complaints
    GET  /api/my/complaints
    GET  /api/complaints/{reference}/tracking

Employee dashboard:
    GET  /employee
    GET  /api/employee/complaints
    GET  /api/employee/complaints/{id}/updates
    POST /api/employee/complaints/{id}/action

Local development prototype.
All state-changing requests require CSRF validation.
"""

import hmac
import json
import os
import secrets

from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from core.database import DATABASE_PATH, initialize_database

from services.auth_service import (
    TooManyAttemptsError,
    register_account,
    authenticate_user,
    create_session,
    get_session_user,
    revoke_session,
)

from services.admin_service import (
    get_admin_overview,
    decide_employee,
)

from services.complaint_service import (
    submit_complaint,
    list_complaints,
    get_citizen_complaints,
    get_citizen_complaint,
    get_citizen_complaint_updates,
    get_dashboard_statistics,
    get_employee_data,
    get_employee_history,
    employee_action,
    get_public_tracking,
    get_complaint_image,
)

from services.image_service import upload_directory


HOST = "127.0.0.1"
PORT = 8000

APP_DIR = Path(__file__).resolve().parent

MAX_REQUEST_SIZE = 32768

# Complaint submissions may carry up to five 5 MB images encoded as
# base64 JSON, so they need a larger (still bounded) body limit.
MAX_COMPLAINT_REQUEST_SIZE = 40 * 1024 * 1024

SESSION_COOKIE_NAME = "civictrack_session"
SESSION_MAX_AGE = 604800

CSRF_COOKIE_NAME = "civictrack_csrf"
CSRF_HEADER = "X-CSRF-Token"

# Shared local operator for the default employee dashboard. This is a
# local development/demo identity, not a production authorization model.
DEFAULT_EMPLOYEE_NAME = "CivicTrack Staff"
DEFAULT_EMPLOYEE_DEPARTMENT = "All Departments"
DEFAULT_EMPLOYEE_SCOPE = "ALL"


class CivicTrackHandler(SimpleHTTPRequestHandler):

    def __init__(self, *args, **kwargs):
        super().__init__(
            *args,
            directory=str(APP_DIR),
            **kwargs,
        )

    # ==========================================
    # JSON RESPONSE
    # ==========================================

    def send_json(self, status, data, headers=None):

        body = json.dumps(data).encode("utf-8")

        self.send_response(status)

        self.send_header(
            "Content-Type",
            "application/json; charset=utf-8",
        )

        self.send_header(
            "Content-Length",
            str(len(body)),
        )

        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")

        self.send_header(
            "Referrer-Policy",
            "strict-origin-when-cross-origin",
        )

        if headers:
            for name, value in headers:
                self.send_header(name, value)

        self.end_headers()
        self.wfile.write(body)

    # ==========================================
    # JSON REQUEST
    # ==========================================

    def read_json(self, max_size=MAX_REQUEST_SIZE):

        try:
            length = int(
                self.headers.get("Content-Length", "0")
            )

        except ValueError:
            raise ValueError("Invalid request length.")

        if length <= 0 or length > max_size:
            raise ValueError("Invalid or oversized request.")

        try:
            raw_data = self.rfile.read(length).decode("utf-8")
            data = json.loads(raw_data)

        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("Invalid JSON.")

        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object.")

        return data

    # ==========================================
    # COOKIE PARSING
    # ==========================================

    def _cookie_value(self, name):
        """
        Extract a cookie by name without allowing malformed,
        unrelated cookie entries to invalidate the entire header.
        """

        raw_cookie = self.headers.get("Cookie", "")

        for part in raw_cookie.split(";"):

            key, separator, value = part.strip().partition("=")

            if not separator or key.strip() != name:
                continue

            value = value.strip()

            if (
                len(value) >= 2
                and value.startswith('"')
                and value.endswith('"')
            ):
                value = value[1:-1]

            return value if value else None

        return None

    # ==========================================
    # SESSION MANAGEMENT
    # ==========================================

    def get_session_token(self):
        return self._cookie_value(SESSION_COOKIE_NAME)

    def get_authenticated_user(self):

        token = self.get_session_token()

        return get_session_user(token)

    def build_session_cookie(self, token):

        cookie = (
            f"{SESSION_COOKIE_NAME}={token}; "
            "HttpOnly; "
            "SameSite=Lax; "
            "Path=/; "
            f"Max-Age={SESSION_MAX_AGE}"
        )

        if os.environ.get("CIVICTRACK_HTTPS") == "1":
            cookie += "; Secure"

        return cookie

    def clear_session_cookie(self):

        cookie = (
            f"{SESSION_COOKIE_NAME}=; "
            "HttpOnly; "
            "SameSite=Lax; "
            "Path=/; "
            "Max-Age=0"
        )

        if os.environ.get("CIVICTRACK_HTTPS") == "1":
            cookie += "; Secure"

        return cookie

    # ==========================================
    # CSRF PROTECTION
    # Double-submit cookie
    # ==========================================

    def csrf_cookie_header(self, token):

        cookie = (
            f"{CSRF_COOKIE_NAME}={token}; "
            "SameSite=Lax; "
            "Path=/; "
            "Max-Age=604800"
        )

        if os.environ.get("CIVICTRACK_HTTPS") == "1":
            cookie += "; Secure"

        return cookie

    def require_csrf(self):
        """Validate the double-submit CSRF cookie and header."""

        raw_cookie = self.headers.get("Cookie", "")

        cookie_matches = [
            part.strip().partition("=")[2].strip()
            for part in raw_cookie.split(";")
            if part.strip().partition("=")[0].strip()
            == CSRF_COOKIE_NAME
        ]

        cookie_token = self._cookie_value(CSRF_COOKIE_NAME)
        header_token = self.headers.get(CSRF_HEADER, "")

        cookie_present = bool(cookie_token)
        header_present = bool(header_token)

        cookie_length = len(cookie_token) if cookie_token else 0
        header_length = len(header_token) if header_token else 0

        tokens_match = (
            bool(cookie_token)
            and bool(header_token)
            and hmac.compare_digest(
                cookie_token,
                header_token,
            )
        )

        valid = (
            cookie_length >= 32
            and header_length >= 32
            and tokens_match
        )

        print(
            "[CSRF DEBUG] "
            f"path={urlsplit(self.path).path} "
            f"cookies={len(cookie_matches)} "
            f"cookie_present={cookie_present} "
            f"header_present={header_present} "
            f"cookie_length={cookie_length} "
            f"header_length={header_length} "
            f"match={tokens_match} "
            f"valid={valid}",
            flush=True,
        )

        return valid

    def send_csrf_failure(self):

        self.send_json(
            403,
            {"error": "Invalid or missing CSRF token."},
        )

    # ==========================================
    # ROLE AND ACCESS CONTROL
    # ==========================================

    def require_role(self, *roles):

        user = self.get_authenticated_user()

        if user is None:
            self.send_json(
                401,
                {"error": "Authentication required."},
            )
            return None

        if user.get("role") not in roles:
            self.send_json(
                403,
                {"error": "You do not have permission."},
            )
            return None

        return user

    def _require_page_role(self, *roles):

        user = self.get_authenticated_user()

        if user is None:
            self.send_response(302)
            self.send_header("Location", "/login")
            self.end_headers()
            return None

        if user.get("role") not in roles:
            self.send_json(
                403,
                {"error": "You do not have permission."},
            )
            return None

        return user

    def employee_scope(self, user):

        if user.get("role") == "admin":
            return user.get("full_name", "Administrator"), "ALL"

        return (
            user.get("full_name"),
            user.get("department"),
        )

    def employee_operator(self):
        """(name, scope, display_department) for this request.

        Anonymous requests use the shared local operator. An authenticated
        employee/admin keeps their existing identity and scope; any other
        authenticated role is still rejected. Returns None after sending an
        error response.
        """

        user = self.get_authenticated_user()

        if user is None:
            return (
                DEFAULT_EMPLOYEE_NAME,
                DEFAULT_EMPLOYEE_SCOPE,
                DEFAULT_EMPLOYEE_DEPARTMENT,
            )

        if user.get("role") not in ("employee", "admin"):
            self.send_json(
                403,
                {"error": "You do not have permission."},
            )
            return None

        employee_name, scope = self.employee_scope(user)

        if scope is None:
            self.send_json(
                403,
                {
                    "error": (
                        "No department assigned to your account."
                    )
                },
            )
            return None

        return (
            employee_name,
            scope,
            "All Departments" if scope == "ALL" else scope,
        )

    def can_view_complaint_image(self, image):
        """Match image access to complaint ownership/staff scope."""

        # Guest complaints have no private owner.
        if image.get("user_id") is None:
            return True

        user = self.get_authenticated_user()

        if user is None:
            # The local shared employee operator is anonymous and has
            # ALL scope, exactly like /api/employee/complaints.
            return True

        role = user.get("role")

        if role == "admin":
            return True

        if role == "employee":
            department = user.get("department")
            return (
                department is not None
                and image.get("department") == department
            )

        # Signed-in citizens only see evidence for their own complaint.
        return user.get("id") == image.get("user_id")

    # ==========================================
    # STATIC FILE SECURITY
    # ==========================================

    def translate_path(self, path):

        url_path = unquote(
            urlsplit(path).path
        )

        if url_path == "/":
            url_path = "/templates/index.html"

        elif url_path == "/employee":
            url_path = "/templates/employee_dashboard.html"

        elif url_path == "/login":
            url_path = "/templates/login.html"

        elif url_path == "/register":
            url_path = "/templates/register.html"

        elif url_path == "/admin":
            url_path = "/templates/admin.html"

        elif url_path == "/my-complaints":
            url_path = "/templates/my_complaints.html"

        requested = (
            APP_DIR / url_path.lstrip("/")
        ).resolve()

        allowed_directories = [
            (APP_DIR / "templates").resolve(),
            (APP_DIR / "static").resolve(),
        ]

        if not any(
            requested.is_relative_to(directory)
            for directory in allowed_directories
        ):
            return str(APP_DIR / "__not_found__")

        if (
            ".before-" in requested.name
            or requested.name.endswith(
                (".bak", ".backup", ".orig")
            )
        ):
            return str(APP_DIR / "__not_found__")

        return str(requested)

    def end_headers(self):

        path = urlsplit(self.path).path

        if path.endswith((".js", ".css", ".html")) or path in (
            "/", "/login", "/register", "/admin", "/employee",
            "/my-complaints",
        ):

            already = any(
                b"cache-control:" in header.lower()
                for header in self._headers_buffer
            )

            if not already:
                self.send_header(
                    "Cache-Control",
                    "no-cache",
                )

        security_headers = (
            ("X-Content-Type-Options", "nosniff"),
            ("X-Frame-Options", "DENY"),
            (
                "Referrer-Policy",
                "strict-origin-when-cross-origin",
            ),
        )

        for name, value in security_headers:

            marker = (
                name.lower() + ":"
            ).encode("ascii")

            already_present = any(
                marker in header.lower()
                for header in self._headers_buffer
            )

            if not already_present:
                self.send_header(name, value)

        super().end_headers()

    def list_directory(self, path):

        self.send_error(
            403,
            "Directory listing disabled",
        )

        return None

    # ==========================================
    # GET REQUESTS
    # ==========================================

    def do_GET(self):

        path = urlsplit(self.path).path

        # HEALTH CHECK

        if path == "/health":

            self.send_json(
                200,
                {
                    "status": "healthy",
                    "service": "CivicTrack",
                    "version": "4.0",
                },
            )
            return

        # CSRF TOKEN

        if path == "/api/auth/csrf":

            token = self._cookie_value(
                CSRF_COOKIE_NAME
            )

            headers = []

            if not token or len(token) < 32:

                token = secrets.token_urlsafe(32)

                headers.append(
                    (
                        "Set-Cookie",
                        self.csrf_cookie_header(token),
                    )
                )

            self.send_json(
                200,
                {"csrf_token": token},
                headers=headers,
            )
            return

        # CURRENT SESSION

        if path == "/api/auth/me":

            user = self.get_authenticated_user()

            if user is None:
                self.send_json(
                    401,
                    {"error": "Authentication required."},
                )
            else:
                self.send_json(
                    200,
                    {"user": user},
                )

            return

        # FAVICON

        if path == "/favicon.ico":

            self.send_response(204)
            self.end_headers()
            return

        # CITIZEN WEBSITE

        if path == "/":

            self.path = "/templates/index.html"
            super().do_GET()
            return

        # EMPLOYEE DASHBOARD

        if path in (
            "/employee",
            "/templates/employee_dashboard.html",
        ):

            self.path = "/templates/employee_dashboard.html"
            super().do_GET()
            return

        # ADMIN DASHBOARD

        if path in (
            "/admin",
            "/templates/admin.html",
        ):

            if self._require_page_role("admin") is None:
                return

            self.path = "/templates/admin.html"
            super().do_GET()
            return

        # PRIVATE CITIZEN COMPLAINT HISTORY

        if path == "/api/my/complaints":

            user = self.get_authenticated_user()

            if user is None:
                self.send_json(
                    401,
                    {"error": "Authentication required."},
                )
                return

            try:
                complaints = get_citizen_complaints(
                    user["id"]
                )

                self.send_json(
                    200,
                    {"complaints": complaints},
                )

            except Exception:
                self.log_error(
                    "Citizen complaint history error"
                )

                self.send_json(
                    500,
                    {
                        "error": (
                            "Could not retrieve your complaints."
                        )
                    },
                )

            return

        # PRIVATE CITIZEN COMPLAINT DETAIL

        my_parts = path.strip("/").split("/")

        if (
            len(my_parts) == 4
            and my_parts[:3] == [
                "api",
                "my",
                "complaints",
            ]
        ):

            user = self.get_authenticated_user()

            if user is None:
                self.send_json(
                    401,
                    {"error": "Authentication required."},
                )
                return

            try:
                complaint_id = int(my_parts[3])

            except ValueError:
                self.send_json(
                    404,
                    {"error": "Complaint not found."},
                )
                return

            complaint = get_citizen_complaint(
                user["id"],
                complaint_id,
            )

            if complaint is None:
                self.send_json(
                    404,
                    {"error": "Complaint not found."},
                )
            else:
                updates = get_citizen_complaint_updates(
                    user["id"],
                    complaint_id,
                )

                if updates is None:
                    self.send_json(
                        404,
                        {"error": "Complaint not found."},
                    )
                else:
                    self.send_json(
                        200,
                        {
                            "complaint": complaint,
                            "updates": updates,
                        },
                    )

            return

        # PUBLIC CITIZEN COMPLAINTS

        if path == "/api/complaints":

            try:
                self.send_json(
                    200,
                    {
                        "complaints": list_complaints(),
                        "statistics": get_dashboard_statistics(),
                    },
                )

            except Exception:
                self.log_error(
                    "Could not retrieve complaints"
                )

                self.send_json(
                    500,
                    {"error": "Could not retrieve complaints."},
                )

            return

        parts = path.strip("/").split("/")

        # PUBLIC COMPLAINT TRACKING

        if (
            len(parts) == 4
            and parts[:2] == ["api", "complaints"]
            and parts[3] == "tracking"
        ):

            try:
                reference = unquote(parts[2])

                tracking = get_public_tracking(reference)

                if tracking is None:
                    self.send_json(
                        404,
                        {"error": "Complaint not found."},
                    )
                else:
                    self.send_json(
                        200,
                        tracking,
                    )

            except Exception:
                self.log_error(
                    "Public tracking error"
                )

                self.send_json(
                    500,
                    {
                        "error": (
                            "Could not retrieve tracking history."
                        )
                    },
                )

            return

        # COMPLAINT EVIDENCE IMAGE

        if (
            len(parts) == 5
            and parts[:2] == ["api", "complaints"]
            and parts[3] == "images"
        ):

            reference = unquote(parts[2])

            try:
                image_id = int(parts[4])
            except ValueError:
                image_id = None

            image = (
                get_complaint_image(reference, image_id)
                if image_id is not None
                else None
            )

            if (
                image is None
                or not self.can_view_complaint_image(image)
            ):
                # Same response for missing and unauthorized images.
                self.send_json(
                    404,
                    {"error": "Image not found."},
                )
                return

            directory = upload_directory().resolve()
            target = (
                directory / image["stored_filename"]
            ).resolve()

            if target.parent != directory or not target.is_file():
                self.send_json(
                    404,
                    {"error": "Image not found."},
                )
                return

            try:
                content = target.read_bytes()
            except OSError:
                self.send_json(
                    404,
                    {"error": "Image not found."},
                )
                return

            mime_type = image["mime_type"]
            if mime_type not in (
                "image/jpeg",
                "image/png",
                "image/webp",
            ):
                mime_type = "application/octet-stream"

            self.send_response(200)
            self.send_header("Content-Type", mime_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Disposition", "inline")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; sandbox",
            )
            self.end_headers()
            self.wfile.write(content)
            return

        # EMPLOYEE DASHBOARD API

        if path == "/api/employee/complaints":

            operator = self.employee_operator()

            if operator is None:
                return

            employee_name, scope, display_department = operator

            try:
                result = get_employee_data(scope)

                result["employee"] = {
                    "name": employee_name,
                    "department": display_department,
                }

                self.send_json(
                    200,
                    result,
                )

            except Exception:
                self.log_error(
                    "Employee dashboard error"
                )

                self.send_json(
                    500,
                    {
                        "error": (
                            "Could not load employee dashboard."
                        )
                    },
                )

            return

        # EMPLOYEE COMPLAINT HISTORY

        if (
            len(parts) == 5
            and parts[:3] == [
                "api",
                "employee",
                "complaints",
            ]
            and parts[4] == "updates"
        ):

            operator = self.employee_operator()

            if operator is None:
                return

            _, scope, _ = operator

            try:
                complaint_id = int(parts[3])

                updates = get_employee_history(
                    complaint_id,
                    scope,
                )

                self.send_json(
                    200,
                    {"updates": updates},
                )

            except ValueError:
                self.send_json(
                    400,
                    {"error": "Invalid complaint ID."},
                )

            except LookupError as error:
                self.send_json(
                    404,
                    {"error": str(error)},
                )

            except Exception:
                self.log_error(
                    "Complaint history error"
                )

                self.send_json(
                    500,
                    {
                        "error": (
                            "Could not load complaint history."
                        )
                    },
                )

            return

        # ADMIN OVERVIEW

        if path == "/api/admin/overview":

            user = self.require_role("admin")

            if user is None:
                return

            try:
                self.send_json(
                    200,
                    get_admin_overview(),
                )

            except Exception:
                self.log_error(
                    "Admin overview error"
                )

                self.send_json(
                    500,
                    {
                        "error": (
                            "Could not load admin dashboard."
                        )
                    },
                )

            return

        # UNKNOWN API

        if path.startswith("/api/"):

            self.send_json(
                404,
                {"error": "API endpoint not found."},
            )
            return

        # STATIC WEBSITE RESOURCES

        self.path = path
        super().do_GET()

    # ==========================================
    # POST REQUESTS
    # ==========================================

    def do_POST(self):

        path = urlsplit(self.path).path

        allowed_paths = {
            "/api/auth/register",
            "/api/auth/login",
            "/api/auth/logout",
            "/api/complaints",
        }

        is_employee_action = (
            path.startswith(
                "/api/employee/complaints/"
            )
            and path.endswith("/action")
        )

        is_admin_decision = (
            path.startswith(
                "/api/admin/employees/"
            )
            and path.endswith("/decision")
        )

        if (
            path not in allowed_paths
            and not is_employee_action
            and not is_admin_decision
        ):

            self.send_json(
                404,
                {"error": "Endpoint not found."},
            )
            return

        # CSRF VALIDATION

        if not self.require_csrf():
            self.send_csrf_failure()
            return

        # LOGOUT

        if path == "/api/auth/logout":

            token = self.get_session_token()

            if token:
                revoke_session(token)

            self.send_json(
                200,
                {"message": "Logged out successfully."},
                headers=[
                    (
                        "Set-Cookie",
                        self.clear_session_cookie(),
                    ),
                ],
            )
            return

        # READ JSON BODY

        try:
            data = self.read_json(
                max_size=(
                    MAX_COMPLAINT_REQUEST_SIZE
                    if path == "/api/complaints"
                    else MAX_REQUEST_SIZE
                )
            )

        except ValueError as error:

            self.send_json(
                400,
                {"error": str(error)},
            )
            return

        # ACCOUNT REGISTRATION

        if path == "/api/auth/register":

            try:
                user = register_account(data)

                old_token = self.get_session_token()

                if old_token:
                    revoke_session(old_token)

                cookie_headers = []

                if user["account_status"] == "active":

                    token = create_session(
                        user["id"]
                    )

                    cookie_headers.append(
                        (
                            "Set-Cookie",
                            self.build_session_cookie(token),
                        )
                    )

                self.send_json(
                    201,
                    {
                        "message": (
                            "Account created successfully."
                        ),
                        "user": user,
                    },
                    headers=cookie_headers,
                )

            except ValueError as error:
                self.send_json(
                    400,
                    {"error": str(error)},
                )

            except Exception:
                self.log_error(
                    "Citizen registration error"
                )

                self.send_json(
                    500,
                    {
                        "error": (
                            "Could not create your account."
                        )
                    },
                )

            return

        # STAFF LOGIN

        if path == "/api/auth/login":

            try:
                user = authenticate_user(
                    data.get("username")
                    or data.get("identifier"),
                    data.get("password"),
                    ip_address=(
                        self.client_address[0]
                        if self.client_address
                        else ""
                    ),
                )

                old_token = self.get_session_token()

                if old_token:
                    revoke_session(old_token)

                token = create_session(
                    user["id"]
                )

                self.send_json(
                    200,
                    {
                        "message": "Login successful.",
                        "user": user,
                    },
                    headers=[
                        (
                            "Set-Cookie",
                            self.build_session_cookie(token),
                        ),
                    ],
                )

            except ValueError as error:
                self.send_json(
                    401,
                    {"error": str(error)},
                )

            except TooManyAttemptsError as error:
                self.send_json(
                    429,
                    {"error": str(error)},
                )

            except PermissionError as error:
                self.send_json(
                    403,
                    {"error": str(error)},
                )

            except Exception:
                self.log_error(
                    "Citizen login error"
                )

                self.send_json(
                    500,
                    {"error": "Could not log in."},
                )

            return

        # CITIZEN COMPLAINT SUBMISSION

        if path == "/api/complaints":

            try:
                user = self.get_authenticated_user()

                complaint = submit_complaint(
                    data,
                    user_id=(
                        user["id"]
                        if user
                        else None
                    ),
                )

                self.send_json(
                    201,
                    {"complaint": complaint},
                )

            except ValueError as error:
                self.send_json(
                    400,
                    {"error": str(error)},
                )

            except Exception:
                self.log_error(
                    "Complaint creation error"
                )

                self.send_json(
                    500,
                    {"error": "Could not save complaint."},
                )

            return

        parts = path.strip("/").split("/")

        # EMPLOYEE ACTIONS

        if (
            len(parts) == 5
            and parts[:3] == [
                "api",
                "employee",
                "complaints",
            ]
            and parts[4] == "action"
        ):

            operator = self.employee_operator()

            if operator is None:
                return

            employee_name, scope, _ = operator

            try:
                complaint_id = int(parts[3])

                action = data.get("action")
                message = data.get("message", "")

                result = employee_action(
                    complaint_id,
                    action,
                    employee_name,
                    scope,
                    message,
                )

                self.send_json(
                    200,
                    {"complaint": result},
                )

            except ValueError as error:
                self.send_json(
                    400,
                    {"error": str(error)},
                )

            except LookupError as error:
                self.send_json(
                    404,
                    {"error": str(error)},
                )

            except PermissionError as error:
                self.send_json(
                    403,
                    {"error": str(error)},
                )

            except Exception:
                self.log_error(
                    "Employee action error"
                )

                self.send_json(
                    500,
                    {
                        "error": (
                            "Could not process employee action."
                        )
                    },
                )

            return

        # ADMIN EMPLOYEE DECISION

        if (
            len(parts) == 5
            and parts[:3] == [
                "api",
                "admin",
                "employees",
            ]
            and parts[4] == "decision"
        ):

            user = self.require_role("admin")

            if user is None:
                return

            try:
                employee_id = int(parts[3])

                employee = decide_employee(
                    employee_id,
                    data.get("action"),
                )

                self.send_json(
                    200,
                    {"employee": employee},
                )

            except ValueError as error:
                self.send_json(
                    400,
                    {"error": str(error)},
                )

            except LookupError as error:
                self.send_json(
                    404,
                    {"error": str(error)},
                )

            except Exception:
                self.log_error(
                    "Admin employee decision error"
                )

                self.send_json(
                    500,
                    {
                        "error": (
                            "Could not process the decision."
                        )
                    },
                )

            return

        self.send_json(
            404,
            {"error": "Endpoint not found."},
        )


# ==========================================
# SERVER STARTUP
# ==========================================

def main():

    initialize_database()

    server = ThreadingHTTPServer(
        (HOST, PORT),
        CivicTrackHandler,
    )

    print()
    print("==========================================")
    print("             CIVICTRACK V4")
    print("          CIVIC MANAGEMENT SYSTEM")
    print("==========================================")
    print()

    print(f"Citizen website:    http://{HOST}:{PORT}/")
    print(f"Employee dashboard: http://{HOST}:{PORT}/employee")
    print(f"Health check:       http://{HOST}:{PORT}/health")

    print()
    print(f"Database: {DATABASE_PATH}")

    print()
    print(
        "Staff authentication "
        "(direct URL /login, not linked publicly):"
    )
    print("  1. Login with username and password")
    print("  2. Session-based authentication")
    print("  3. Logout and session revocation")

    print()
    print("Citizen complaint ownership:")
    print("  1. Guest complaint submission")
    print("  2. Authenticated complaint ownership")
    print("  3. Private citizen complaint history")

    print()
    print("Employee workflow:")
    print("  1. Review complaints")
    print("  2. Approve or reject")
    print("  3. Take responsibility")
    print("  4. Add progress updates")
    print("  5. Mark complaints resolved")
    print("  6. View complaint history")

    print()
    print("Employee access: Login required (employee or admin)")
    print("Server scope: Local development only")
    print()
    print("Press Ctrl+C to stop.")
    print()

    try:
        server.serve_forever()

    except KeyboardInterrupt:
        print("\nShutting down CivicTrack...")

    finally:
        server.server_close()


if __name__ == "__main__":
    main()

