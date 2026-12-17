
"""
CivicTrack Authentication Service

Handles:
- Citizen and employee registration (username + password only)
- Argon2id password hashing (legacy scrypt hashes still verify)
- Login verification with rate limiting
- Session creation and validation
- Session revocation

No email, Google, or external identity provider is used for
citizen authentication. The legacy email-verification helpers at
the bottom of this module are retained for backward compatibility
with existing accounts/tokens but are no longer part of the
registration or login flow.
"""

import hashlib
import hmac
import re
import secrets
import sqlite3

from datetime import datetime, timedelta, timezone

from core.database import get_connection

try:
    from argon2 import PasswordHasher, Type
    from argon2.exceptions import VerificationError as _Argon2VerifyError

    # Explicit Argon2id with the argon2-cffi recommended defaults.
    _ARGON2_HASHER = PasswordHasher(type=Type.ID)
except Exception:  # pragma: no cover - argon2-cffi not installed
    _ARGON2_HASHER = None
    _Argon2VerifyError = Exception


# =====================================================
# SECURITY CONFIGURATION
# =====================================================

# Legacy scrypt parameters (existing hashes remain verifiable).
SCRYPT_N = 2 ** 17
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAXMEM = 256 * 1024 * 1024

PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 128

SESSION_DURATION_DAYS = 7

# Login rate limiting: at most this many failures per
# (normalized username, IP) inside the rolling window, plus a
# broader per-IP cap that slows username spraying.
LOGIN_MAX_FAILURES = 5
LOGIN_MAX_IP_FAILURES = 25
LOGIN_WINDOW_MINUTES = 15


class TooManyAttemptsError(Exception):
    """Raised when login rate limiting blocks an attempt."""


# =====================================================
# VALIDATION RULES
# =====================================================

USERNAME_PATTERN = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,29}$"
)

EMAIL_PATTERN = re.compile(
    r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
)

ALLOWED_DEPARTMENTS = {
    "Public Works",
    "Electrical",
    "Water Supply",
    "Drainage",
    "Sanitation",
    "General Services",
}


# =====================================================
# PASSWORD HASHING
# =====================================================

def validate_password(password, username=None):
    """Enforce the server-side password policy."""

    if not isinstance(password, str) or not password:
        raise ValueError("Password is required.")

    if not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
        raise ValueError(
            f"Password must contain between "
            f"{PASSWORD_MIN_LENGTH} and "
            f"{PASSWORD_MAX_LENGTH} characters."
        )

    if len(password.encode("utf-8")) > 1024:
        raise ValueError("Password is too long.")

    if not any(c.isalpha() for c in password):
        raise ValueError("Password must contain at least one letter.")

    if not any(c.isdigit() for c in password):
        raise ValueError("Password must contain at least one number.")

    if not password.strip():
        raise ValueError("Password must contain more than spaces.")

    if (
        isinstance(username, str)
        and password.casefold() == username.strip().casefold()
    ):
        raise ValueError("Password must not be the same as your username.")


def _validate_password_only(password):
    validate_password(password)


def hash_password(password, username=None):

    validate_password(password, username)

    if _ARGON2_HASHER is not None:
        # Argon2id (argon2-cffi defaults) in PHC string format.
        return _ARGON2_HASHER.hash(password)

    password_bytes = password.encode("utf-8")

    salt = secrets.token_bytes(16)

    password_digest = hashlib.scrypt(
        password_bytes,
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=SCRYPT_MAXMEM,
        dklen=64,
    )

    return (
        f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}"
        f"${salt.hex()}${password_digest.hex()}"
    )


# =====================================================
# PASSWORD VERIFICATION
# =====================================================

def verify_password(password, stored_hash):

    if not isinstance(password, str):
        return False

    if not isinstance(stored_hash, str):
        return False

    if stored_hash.startswith("$argon2"):
        if _ARGON2_HASHER is None:
            return False
        try:
            return _ARGON2_HASHER.verify(stored_hash, password)
        except Exception:
            return False

    try:

        (
            algorithm,
            n,
            r,
            p,
            salt_hex,
            digest_hex,
        ) = stored_hash.split("$")

        if algorithm != "scrypt":
            return False

        if (
            int(n) != SCRYPT_N
            or int(r) != SCRYPT_R
            or int(p) != SCRYPT_P
        ):
            return False

        salt = bytes.fromhex(salt_hex)
        expected_digest = bytes.fromhex(digest_hex)

        if len(salt) != 16 or len(expected_digest) != 64:
            return False

        calculated_digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=SCRYPT_N,
            r=SCRYPT_R,
            p=SCRYPT_P,
            maxmem=SCRYPT_MAXMEM,
            dklen=64,
        )

        return hmac.compare_digest(
            calculated_digest,
            expected_digest,
        )

    except (ValueError, TypeError, OverflowError):
        return False


# =====================================================
# PUBLIC USER DATA
# Never expose password hashes or session tokens.
# =====================================================

_DUMMY_HASH = None


def _dummy_hash():
    """A real-format hash used to equalize login timing."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("timing-equalizer-password-123!")
    return _DUMMY_HASH


def _row_value(row, key, default=None):
    try:
        value = row[key]
    except Exception:
        return default
    return default if value is None else value


def public_user(user):

    return {
        "id": user["id"],
        "full_name": user["full_name"],
        "username": user["username"],
        "role": _row_value(user, "role", "citizen"),
        "account_status": _row_value(
            user, "account_status", "active"
        ),
        "is_active": bool(
            _row_value(user, "is_active", 1)
        ) and _row_value(user, "account_status", "active") == "active",
        "email_verified": bool(
            _row_value(user, "email_verified", 0)
        ),
        "department": _row_value(user, "department"),
        "created_at": user["created_at"],
        "updated_at": _row_value(user, "updated_at"),
    }

# =====================================================
# ACCOUNT REGISTRATION
# =====================================================

def normalize_username(username):
    return username.strip().casefold() if isinstance(username, str) else ""


def _validate_registration_fields(data):
    full_name = data.get("full_name")
    username = data.get("username")
    password = data.get("password")

    if not isinstance(full_name, str) or not full_name.strip():
        raise ValueError("Full name is required.")
    full_name = full_name.strip()
    if not 2 <= len(full_name) <= 100:
        raise ValueError("Full name must contain 2-100 characters.")

    if not isinstance(username, str) or not username.strip():
        raise ValueError("Username is required.")
    username = username.strip()
    if not USERNAME_PATTERN.fullmatch(username):
        raise ValueError(
            "Username must contain 3-30 characters and use "
            "letters, numbers, dots, underscores or hyphens."
        )

    if not isinstance(password, str) or not password:
        raise ValueError("Password is required.")

    # Confirmation is optional for the simple citizen flow; when a
    # client does send it, it must still match.
    confirm_password = data.get("confirm_password")
    if confirm_password is not None:
        if not isinstance(confirm_password, str) or not confirm_password:
            raise ValueError("Please confirm your password.")
        if confirm_password != password:
            raise ValueError("Passwords do not match.")

    validate_password(password, username)
    return full_name, username, password


def _insert_user(full_name, username, password_hash, role,
                 account_status, department):
    normalized = normalize_username(username)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with get_connection() as connection:
        existing = connection.execute(
            """
            SELECT id FROM users
            WHERE normalized_username = ?
               OR username = ? COLLATE NOCASE
            """,
            (normalized, username),
        ).fetchone()
        if existing:
            raise ValueError("That username is already registered.")
        try:
            cursor = connection.execute(
                """
                INSERT INTO users (
                    full_name, email, password_hash, username,
                    normalized_username, role, account_status,
                    email_verified, department, is_active,
                    created_at, updated_at
                )
                VALUES (?, NULL, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                """,
                (
                    full_name, password_hash, username, normalized,
                    role, account_status, department,
                    1 if account_status == "active" else 0, now, now,
                ),
            )
        except sqlite3.IntegrityError as error:
            raise ValueError(
                "That username is already registered."
            ) from error
        user = connection.execute(
            "SELECT * FROM users WHERE id = ?", (cursor.lastrowid,)
        ).fetchone()
        return public_user(user)


def register_account(data):
    """Public registration: citizens (active) and employees
    (pending admin approval). Administrator can never self-register.
    Any email field sent by legacy clients is ignored/not stored."""

    if not isinstance(data, dict):
        raise ValueError("Invalid registration data.")

    requested_role = data.get("role") or "citizen"
    if requested_role not in ("citizen", "employee"):
        raise ValueError("Public registration is for citizens only.")

    full_name, username, password = _validate_registration_fields(data)
    password_hash = hash_password(password, username)

    if requested_role == "employee":
        department = data.get("department")
        if department not in ALLOWED_DEPARTMENTS:
            raise ValueError("Please choose a valid department.")
        account_status, dept_value = "pending_approval", department
    else:
        account_status, dept_value = "active", None

    try:
        return _insert_user(
            full_name, username, password_hash, requested_role,
            account_status, dept_value,
        )
    except ValueError:
        raise
    except Exception as error:
        if isinstance(error, sqlite3.IntegrityError):
            raise ValueError(
                "That username is already registered."
            ) from error
        raise


def create_privileged_account(full_name, username, password,
                              role, department=None):
    """Create an active employee/admin account (bootstrap scripts only)."""
    if role not in ("employee", "admin"):
        raise ValueError("Invalid privileged role.")
    if role == "employee" and department not in ALLOWED_DEPARTMENTS:
        raise ValueError("Please choose a valid department.")
    data = {
        "full_name": full_name,
        "username": username,
        "password": password,
        "confirm_password": password,
    }
    full_name, username, password = _validate_registration_fields(data)
    return _insert_user(
        full_name, username, hash_password(password, username),
        role, "active", department if role == "employee" else None,
    )


# =====================================================
# ACCOUNT LOGIN
# =====================================================

def _clean_ip(ip_address):
    if not isinstance(ip_address, str):
        return ""
    return ip_address.strip()[:64]


def _record_login_attempt(normalized, ip_address, success):
    try:
        ip = _clean_ip(ip_address)
        with get_connection() as connection:
            if success:
                # A successful login clears prior failures for this
                # account/IP pair so legitimate users are not locked out
                # by older typos.
                connection.execute(
                    """
                    DELETE FROM login_attempts
                    WHERE username_normalized = ?
                      AND ip_address = ?
                      AND success = 0
                    """,
                    (normalized, ip),
                )
            connection.execute(
                """
                INSERT INTO login_attempts
                    (username_normalized, ip_address, success)
                VALUES (?, ?, ?)
                """,
                (normalized, ip, 1 if success else 0),
            )
            connection.execute(
                "DELETE FROM login_attempts "
                "WHERE created_at <= datetime('now', '-1 day')"
            )
    except Exception:
        pass  # rate-limit bookkeeping must never break login entirely


def _failed_attempts(normalized, ip_address):
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT COUNT(*) AS n FROM login_attempts
            WHERE username_normalized = ? AND ip_address = ?
              AND success = 0
              AND created_at > datetime('now', ?)
            """,
            (normalized, _clean_ip(ip_address),
             f"-{LOGIN_WINDOW_MINUTES} minutes"),
        ).fetchone()
    return row["n"] if row else 0


def _failed_ip_attempts(ip_address):
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT COUNT(*) AS n FROM login_attempts
            WHERE ip_address = ?
              AND success = 0
              AND created_at > datetime('now', ?)
            """,
            (_clean_ip(ip_address),
             f"-{LOGIN_WINDOW_MINUTES} minutes"),
        ).fetchone()
    return row["n"] if row else 0


def _upgrade_password_hash(user_id, password):
    """Upgrade a verified legacy hash to Argon2id transparently."""
    if _ARGON2_HASHER is None:
        return
    try:
        new_hash = _ARGON2_HASHER.hash(password)
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        with get_connection() as connection:
            connection.execute(
                """
                UPDATE users
                SET password_hash = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_hash, now, user_id),
            )
    except Exception:
        pass  # login already succeeded; upgrade is best-effort


def authenticate_user(identifier, password, ip_address=""):
    """Verify username+password for any role. Never reveals whether
    the username exists (same message, dummy hash on miss)."""

    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError("Username is required.")

    if not isinstance(password, str) or not password:
        raise ValueError("Password is required.")

    username = identifier.strip()
    normalized = normalize_username(username)
    ip = _clean_ip(ip_address)

    if (
        _failed_attempts(normalized, ip) >= LOGIN_MAX_FAILURES
        or _failed_ip_attempts(ip) >= LOGIN_MAX_IP_FAILURES
    ):
        raise TooManyAttemptsError(
            "Too many failed login attempts. "
            "Please wait a few minutes and try again."
        )

    with get_connection() as connection:
        user = connection.execute(
            """
            SELECT * FROM users
            WHERE normalized_username = ?
               OR (normalized_username IS NULL
                   AND username = ? COLLATE NOCASE)
            """,
            (normalized, username),
        ).fetchone()

    if user is None:
        verify_password(password, _dummy_hash())  # timing equalizer
        _record_login_attempt(normalized, ip, False)
        raise ValueError("Invalid username or password.")

    stored_hash = user["password_hash"]
    if not verify_password(password, stored_hash):
        _record_login_attempt(normalized, ip, False)
        raise ValueError("Invalid username or password.")

    status = _row_value(user, "account_status", "active")
    if status != "active" or not _row_value(user, "is_active", 1):
        _record_login_attempt(normalized, ip, False)
        if status == "pending_approval":
            raise PermissionError(
                "Your account is awaiting administrator approval."
            )
        raise PermissionError("Your account is not currently active.")

    # Upgrade legacy scrypt (or older Argon2) hashes on successful login.
    if isinstance(stored_hash, str) and not stored_hash.startswith("$argon2"):
        _upgrade_password_hash(user["id"], password)

    _record_login_attempt(normalized, ip, True)
    return public_user(user)


# =====================================================
# SESSION CREATION
# Store only the SHA-256 hash in SQLite.
# =====================================================

def create_session(user_id):

    if not isinstance(user_id, int) or user_id <= 0:
        raise ValueError("Invalid user ID.")

    raw_token = secrets.token_urlsafe(32)

    token_hash = hashlib.sha256(
        raw_token.encode("utf-8")
    ).hexdigest()

    expires_at = (
        datetime.now(timezone.utc)
        + timedelta(days=SESSION_DURATION_DAYS)
    ).strftime("%Y-%m-%d %H:%M:%S")

    with get_connection() as connection:

        connection.execute(
            """
            DELETE FROM user_sessions
            WHERE expires_at <= CURRENT_TIMESTAMP
            """
        )

        user = connection.execute(
            "SELECT id FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()

        if user is None:
            raise ValueError("User does not exist.")

        connection.execute(
            """
            INSERT INTO user_sessions (
                user_id,
                token_hash,
                expires_at
            )
            VALUES (?, ?, ?)
            """,
            (user_id, token_hash, expires_at),
        )

    return raw_token


# =====================================================
# SESSION VALIDATION
# =====================================================

def get_session_user(raw_token):

    if not isinstance(raw_token, str) or not raw_token:
        return None

    if len(raw_token) > 128:
        return None

    token_hash = hashlib.sha256(
        raw_token.encode("utf-8")
    ).hexdigest()

    with get_connection() as connection:

        user = connection.execute(
            """
            SELECT users.*
            FROM user_sessions
            JOIN users
                ON users.id = user_sessions.user_id
            WHERE user_sessions.token_hash = ?
              AND user_sessions.expires_at > CURRENT_TIMESTAMP
            """,
            (token_hash,),
        ).fetchone()

    if user is None:
        return None

    if user["account_status"] != "active":
        return None

    if not _row_value(user, "is_active", 1):
        return None

    return public_user(user)


# =====================================================
# SESSION LOGOUT
# =====================================================

def revoke_session(raw_token):

    if not isinstance(raw_token, str) or not raw_token:
        return False

    if len(raw_token) > 128:
        return False

    token_hash = hashlib.sha256(
        raw_token.encode("utf-8")
    ).hexdigest()

    with get_connection() as connection:

        cursor = connection.execute(
            """
            DELETE FROM user_sessions
            WHERE token_hash = ?
            """,
            (token_hash,),
        )

        return cursor.rowcount > 0


# =====================================================
# EMAIL VERIFICATION TOKEN GENERATION
# =====================================================

def create_email_verification_token(user_id):

    if not isinstance(user_id, int) or user_id <= 0:
        raise ValueError("Invalid user ID.")

    raw_token = secrets.token_urlsafe(32)

    token_hash = hashlib.sha256(
        raw_token.encode("utf-8")
    ).hexdigest()

    expires_at = (
        datetime.now(timezone.utc)
        + timedelta(minutes=30)
    ).strftime("%Y-%m-%d %H:%M:%S")

    with get_connection() as connection:

        user = connection.execute(
            """
            SELECT id, email_verified
            FROM users
            WHERE id = ?
            """,
            (user_id,),
        ).fetchone()

        if user is None:
            raise ValueError("User does not exist.")

        if user["email_verified"]:
            raise ValueError("Email is already verified.")

        connection.execute(
            """
            DELETE FROM auth_tokens
            WHERE user_id = ?
              AND token_type = 'email_verification'
            """,
            (user_id,),
        )

        connection.execute(
            """
            INSERT INTO auth_tokens (
                user_id,
                token_type,
                token_hash,
                expires_at
            )
            VALUES (?, 'email_verification', ?, ?)
            """,
            (user_id, token_hash, expires_at),
        )

    return raw_token


# =====================================================
# EMAIL VERIFICATION TOKEN VALIDATION
# =====================================================

def verify_email_token(raw_token):

    if not isinstance(raw_token, str):
        return False

    if not 20 <= len(raw_token) <= 128:
        return False

    token_hash = hashlib.sha256(
        raw_token.encode("utf-8")
    ).hexdigest()

    with get_connection() as connection:

        connection.execute("BEGIN IMMEDIATE")

        token = connection.execute(
            """
            SELECT id, user_id
            FROM auth_tokens
            WHERE token_hash = ?
              AND token_type = 'email_verification'
              AND used_at IS NULL
              AND expires_at > CURRENT_TIMESTAMP
            """,
            (token_hash,),
        ).fetchone()

        if token is None:
            return False

        result = connection.execute(
            """
            UPDATE auth_tokens
            SET used_at = CURRENT_TIMESTAMP
            WHERE id = ?
              AND used_at IS NULL
              AND expires_at > CURRENT_TIMESTAMP
            """,
            (token["id"],),
        )

        if result.rowcount != 1:
            return False

        result = connection.execute(
            """
            UPDATE users
            SET email_verified = 1
            WHERE id = ?
            """,
            (token["user_id"],),
        )

        return result.rowcount == 1


def get_user_for_verification_resend(email):
    """Look up a user for resend without exposing account existence publicly."""
    if not isinstance(email, str) or not email.strip() or len(email) > 254:
        return None

    normalized = email.strip().lower()
    with get_connection() as connection:
        user = connection.execute(
            "SELECT * FROM users WHERE email = ? COLLATE NOCASE",
            (normalized,),
        ).fetchone()

    return public_user(user) if user else None


def can_resend_verification_email(user_id):
    """Allow at most one newly issued verification token per minute."""
    if not isinstance(user_id, int) or user_id <= 0:
        return False

    with get_connection() as connection:
        recent = connection.execute(
            """SELECT 1 FROM auth_tokens
               WHERE user_id = ?
                 AND token_type = 'email_verification'
                 AND created_at > datetime('now', '-1 minute')
               LIMIT 1""",
            (user_id,),
        ).fetchone()

    return recent is None
