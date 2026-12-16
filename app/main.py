
"""
CivicTrack V4 - Main HTTP Server

Citizen website:
    GET  /

Health check:
    GET  /health

Citizen authentication:
    POST /api/auth/register
    POST /api/auth/login
    GET  /api/auth/me
    POST /api/auth/logout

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
Employee actions are intentionally accessible without login.
"""

import json
import os

from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from core.database import DATABASE_PATH, initialize_database

from services.auth_service import (
    register_account,
    authenticate_user,
    create_session,
    get_session_user,
    revoke_session,
)

from services.complaint_service import (
    submit_complaint,
    list_complaints,
    get_citizen_complaints,
    get_dashboard_statistics,
    get_employee_data,
    get_employee_history,
    employee_action,
    get_public_tracking,
)


HOST = "127.0.0.1"
PORT = 8000

APP_DIR = Path(__file__).resolve().parent

MAX_REQUEST_SIZE = 32768

SESSION_COOKIE_NAME = "civictrack_session"
SESSION_MAX_AGE = 604800

DEMO_EMPLOYEE = {
    "name": "CivicTrack Employee",
    "department": "All Departments",
}

EMPLOYEE_SCOPE = "ALL"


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

        if headers:
            for name, value in headers:
                self.send_header(name, value)

        self.end_headers()

        self.wfile.write(body)

    # ==========================================
    # JSON REQUEST
    # ==========================================

    def read_json(self):

        try:
            length = int(
                self.headers.get("Content-Length", "0")
            )

        except ValueError:
            raise ValueError("Invalid request length.")

        if length <= 0 or length > MAX_REQUEST_SIZE:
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
    # SESSION MANAGEMENT
    # ==========================================

    def get_session_token(self):

        cookie = SimpleCookie()

        try:
            cookie.load(
                self.headers.get("Cookie", "")
            )

        except Exception:
            return None

        morsel = cookie.get(SESSION_COOKIE_NAME)

        if morsel is None:
            return None

        return morsel.value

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

        return str(requested)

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

        # ======================================
        # APPLICATION HEALTH CHECK
        # ======================================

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

        # ======================================
        # CURRENT CITIZEN SESSION
        # ======================================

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

        # ======================================
        # FAVICON
        # ======================================

        if path == "/favicon.ico":

            self.send_response(204)
            self.end_headers()

            return

        # ======================================
        # CITIZEN WEBSITE
        # ======================================

        if path == "/":

            self.path = "/templates/index.html"

            super().do_GET()

            return

        # ======================================
        # EMPLOYEE DASHBOARD
        # Existing prototype access preserved.
        # ======================================

        if path == "/employee":

            self.path = "/templates/employee_dashboard.html"

            super().do_GET()

            return

        # ======================================
        # PRIVATE CITIZEN COMPLAINT HISTORY
        # ======================================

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

        # ======================================
        # PUBLIC CITIZEN COMPLAINTS
        # ======================================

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

        # ======================================
        # PUBLIC COMPLAINT TRACKING
        # ======================================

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

        # ======================================
        # EMPLOYEE DASHBOARD API
        # ======================================

        if path == "/api/employee/complaints":

            try:
                result = get_employee_data(
                    EMPLOYEE_SCOPE
                )

                result["employee"] = DEMO_EMPLOYEE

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

        # ======================================
        # EMPLOYEE COMPLAINT HISTORY
        # ======================================

        if (
            len(parts) == 5
            and parts[:3] == [
                "api",
                "employee",
                "complaints",
            ]
            and parts[4] == "updates"
        ):

            try:
                complaint_id = int(parts[3])

                updates = get_employee_history(
                    complaint_id,
                    EMPLOYEE_SCOPE,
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

        # ======================================
        # UNKNOWN API
        # ======================================

        if path.startswith("/api/"):

            self.send_json(
                404,
                {"error": "API endpoint not found."},
            )

            return

        # ======================================
        # STATIC WEBSITE RESOURCES
        # ======================================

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
            path.startswith("/api/employee/complaints/")
            and path.endswith("/action")
        )

        if (
            path not in allowed_paths
            and not is_employee_action
        ):

            self.send_json(
                404,
                {"error": "Endpoint not found."},
            )

            return

        # ======================================
        # CITIZEN LOGOUT
        # Does not require a JSON request body.
        # ======================================

        if path == "/api/auth/logout":

            token = self.get_session_token()

            if token:
                revoke_session(token)

            self.send_json(
                200,
                {
                    "message": "Logged out successfully."
                },
                headers=[
                    (
                        "Set-Cookie",
                        self.clear_session_cookie(),
                    ),
                ],
            )

            return

        # ======================================
        # READ JSON REQUEST
        # ======================================

        try:
            data = self.read_json()

        except ValueError as error:

            self.send_json(
                400,
                {"error": str(error)},
            )

            return

        # ======================================
        # CITIZEN REGISTRATION
        # Automatically creates a session.
        # ======================================

        if path == "/api/auth/register":

            try:
                user = register_account(data)

                token = create_session(
                    user["id"]
                )

                self.send_json(
                    201,
                    {
                        "message": (
                            "Account created successfully."
                        ),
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

        # ======================================
        # CITIZEN LOGIN
        # Username and password only.
        # ======================================

        if path == "/api/auth/login":

            try:
                user = authenticate_user(
                    data.get("username"),
                    data.get("password"),
                )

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

        # ======================================
        # CITIZEN COMPLAINT SUBMISSION
        # Guest submissions remain supported.
        # Ownership comes from the session only.
        # ======================================

        if path == "/api/complaints":

            try:
                user = self.get_authenticated_user()

                complaint = submit_complaint(
                    data,
                    user_id=user["id"] if user else None,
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

        # ======================================
        # EMPLOYEE ACTIONS
        # Existing prototype behavior preserved.
        # ======================================

        parts = path.strip("/").split("/")

        if (
            len(parts) == 5
            and parts[:3] == [
                "api",
                "employee",
                "complaints",
            ]
            and parts[4] == "action"
        ):

            try:
                complaint_id = int(parts[3])

                action = data.get("action")
                message = data.get("message", "")

                result = employee_action(
                    complaint_id,
                    action,
                    DEMO_EMPLOYEE["name"],
                    EMPLOYEE_SCOPE,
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
    print("Citizen authentication:")
    print("  1. Register with username and password")
    print("  2. Automatic login after registration")
    print("  3. Login with username and password")
    print("  4. Session-based authentication")
    print("  5. Logout and session revocation")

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
    print("Employee access: No login required")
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

