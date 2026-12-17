
"""
CivicTrack database infrastructure and migrations.

Features:
- Citizen account management
- Secure session storage
- Complaint ownership
- Complaint history and status tracking
- Automatic database migrations
"""

import sqlite3

from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]

DATABASE_PATH = PROJECT_ROOT / "data" / "civictrack.db"

# Expected schema pieces used to detect whether an existing database
# needs a migration (and therefore a safety backup) before startup.
EXPECTED_TABLES = {
    "users",
    "login_attempts",
    "auth_tokens",
    "user_sessions",
    "complaints",
    "complaint_updates",
    "complaint_images",
    "geocode_cache",
}

EXPECTED_USER_COLUMNS = {
    "id", "full_name", "email", "password_hash", "created_at",
    "username", "normalized_username", "role", "account_status",
    "email_verified", "department", "updated_at", "is_active",
}

EXPECTED_COMPLAINT_COLUMNS = {
    "id", "reference", "title", "category", "location", "description",
    "status", "created_at", "user_id", "review_status", "department",
    "assigned_employee", "rejection_reason", "resolution_note",
    "updated_at", "latitude", "longitude", "location_accuracy",
    "location_source", "geocoded_at",
}

EXPECTED_COMPLAINT_UPDATE_COLUMNS = {
    "id", "complaint_id", "actor_name", "action", "message",
    "previous_status", "new_status", "created_at",
}

EXPECTED_COMPLAINT_IMAGE_COLUMNS = {
    "id", "complaint_id", "stored_filename", "original_filename",
    "mime_type", "file_size", "created_at",
}

EXPECTED_INDEXES = {
    "idx_users_normalized_username",
    "idx_users_username",
    "idx_auth_tokens_user",
    "idx_login_attempts_lookup",
    "idx_complaints_user",
    "idx_sessions_user",
    "idx_complaint_review",
    "idx_complaint_updates",
    "idx_complaint_images",
    "idx_sessions_expiry",
}


# ==========================================
# BACKUPS
# ==========================================

def backup_database(label="pre-migration"):
    """Create a consistent timestamped backup next to DATABASE_PATH.

    Uses SQLite's online backup API so the copy is transactionally
    consistent. Returns the backup Path (or None when no database
    file exists yet). Existing backups are never overwritten.
    """

    if not DATABASE_PATH.exists():
        return None

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    backup_path = DATABASE_PATH.with_name(
        f"{DATABASE_PATH.name}.{label}-{stamp}"
    )
    counter = 1
    while backup_path.exists():
        backup_path = DATABASE_PATH.with_name(
            f"{DATABASE_PATH.name}.{label}-{stamp}-{counter}"
        )
        counter += 1

    source = sqlite3.connect(DATABASE_PATH)
    destination = sqlite3.connect(backup_path)
    try:
        source.backup(destination)
    except Exception:
        destination.close()
        source.close()
        try:
            backup_path.unlink()
        except OSError:
            pass
        raise
    destination.close()
    source.close()
    return backup_path


def _schema_needs_migration():
    """True when an existing database is missing expected schema pieces."""

    if not DATABASE_PATH.exists() or DATABASE_PATH.stat().st_size == 0:
        return False

    try:
        connection = sqlite3.connect(
            f"file:{DATABASE_PATH}?mode=ro", uri=True
        )
    except sqlite3.Error:
        return True

    try:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        if not EXPECTED_TABLES.issubset(tables):
            return True

        checks = (
            ("users", EXPECTED_USER_COLUMNS),
            ("complaints", EXPECTED_COMPLAINT_COLUMNS),
            ("complaint_updates", EXPECTED_COMPLAINT_UPDATE_COLUMNS),
            ("complaint_images", EXPECTED_COMPLAINT_IMAGE_COLUMNS),
        )
        for table, expected_columns in checks:
            columns = {
                row[1]
                for row in connection.execute(
                    f"PRAGMA table_info({table})"
                ).fetchall()
            }
            if not expected_columns.issubset(columns):
                return True

        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        }
        if not EXPECTED_INDEXES.issubset(indexes):
            return True

        # Data migration: existing usernames not yet normalized.
        row = connection.execute("""
            SELECT 1 FROM users
            WHERE username IS NOT NULL
              AND trim(username) != ''
              AND (normalized_username IS NULL
                   OR normalized_username = '')
            LIMIT 1
        """).fetchone()
        if row is not None:
            return True

        return False
    except sqlite3.Error:
        return True
    finally:
        connection.close()


# ==========================================
# DATABASE CONNECTION
# ==========================================

@contextmanager
def get_connection():

    DATABASE_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    connection = sqlite3.connect(
        DATABASE_PATH,
        timeout=10,
    )

    connection.row_factory = sqlite3.Row

    connection.execute("PRAGMA foreign_keys = ON")

    try:
        yield connection
        connection.commit()

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


# ==========================================
# DATABASE INITIALIZATION
# ==========================================

def initialize_database():

    # Back up an existing database before applying any pending schema
    # or data migration. Fresh databases and already-migrated
    # databases do not create a backup. Safe to run repeatedly.
    if _schema_needs_migration():
        backup_database("pre-migration")

    with get_connection() as connection:

        # ==========================================
        # CITIZEN ACCOUNTS
        # ==========================================

        connection.execute("""
            CREATE TABLE IF NOT EXISTS users (

                id INTEGER PRIMARY KEY AUTOINCREMENT,

                full_name TEXT NOT NULL,

                email TEXT UNIQUE COLLATE NOCASE,

                password_hash TEXT NOT NULL,

                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                username TEXT,

                normalized_username TEXT,

                role TEXT NOT NULL DEFAULT 'citizen'
                CHECK(role IN ('citizen', 'employee', 'admin')),

                account_status TEXT NOT NULL DEFAULT 'active'
                CHECK(account_status IN (
                    'active',
                    'pending_approval',
                    'rejected',
                    'suspended'
                )),

                email_verified INTEGER NOT NULL DEFAULT 0
                CHECK(email_verified IN (0, 1)),

                department TEXT,

                updated_at TEXT,

                is_active INTEGER NOT NULL DEFAULT 1
                CHECK(is_active IN (0, 1))

            )
        """)

        
        # ==========================================
        # V3 USER ACCOUNT MIGRATIONS
        # ==========================================

        existing_user_columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(users)"
            ).fetchall()
        }

        user_columns = {

            "username": "TEXT",

            "role": """
                TEXT NOT NULL DEFAULT 'citizen'
                CHECK(role IN ('citizen', 'employee', 'admin'))
            """,

            "account_status": """
                TEXT NOT NULL DEFAULT 'active'
                CHECK(account_status IN (
                    'active',
                    'pending_approval',
                    'rejected',
                    'suspended'
                ))
            """,

            "email_verified": """
                INTEGER NOT NULL DEFAULT 0
                CHECK(email_verified IN (0, 1))
            """,

            "department": "TEXT",

            "normalized_username": "TEXT",

            "updated_at": "TEXT",

            "is_active": """
                INTEGER NOT NULL DEFAULT 1
                CHECK(is_active IN (0, 1))
            """,

        }

        for column_name, definition in user_columns.items():

            if column_name not in existing_user_columns:

                connection.execute(
                    f"ALTER TABLE users ADD COLUMN "
                    f"{column_name} {definition}"
                )


        # Backfill normalized usernames / timestamps / active flag.
        # Idempotent: safe to run on every startup. Uses the same
        # casefold normalization as the authentication service.
        user_rows = connection.execute("""
            SELECT id, username, normalized_username
            FROM users
            WHERE username IS NOT NULL
        """).fetchall()

        for row in user_rows:
            normalized = row["username"].strip().casefold()
            if not normalized:
                if row["normalized_username"] is not None:
                    connection.execute(
                        "UPDATE users SET normalized_username = NULL "
                        "WHERE id = ?",
                        (row["id"],),
                    )
            elif row["normalized_username"] != normalized:
                connection.execute(
                    "UPDATE users SET normalized_username = ? WHERE id = ?",
                    (normalized, row["id"]),
                )

        connection.execute("""
            UPDATE users
            SET updated_at = COALESCE(updated_at, created_at)
            WHERE updated_at IS NULL
        """)

        # account_status remains the source of truth for approval state;
        # is_active is its derived boolean equivalent.
        connection.execute("""
            UPDATE users
            SET is_active = CASE
                WHEN account_status = 'active' THEN 1 ELSE 0 END
        """)

        connection.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_users_normalized_username
            ON users(normalized_username)
            WHERE normalized_username IS NOT NULL
        """)

        # ==========================================
        # LOGIN ATTEMPTS (rate limiting)
        # ==========================================

        connection.execute("""
            CREATE TABLE IF NOT EXISTS login_attempts (

                id INTEGER PRIMARY KEY AUTOINCREMENT,

                username_normalized TEXT NOT NULL,

                ip_address TEXT NOT NULL DEFAULT '',

                success INTEGER NOT NULL DEFAULT 0
                CHECK(success IN (0, 1)),

                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP

            )
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_login_attempts_lookup
            ON login_attempts(username_normalized, ip_address, created_at)
        """)

        # ==========================================
        # AUTHENTICATION TOKENS
        # ==========================================

        connection.execute("""
            CREATE TABLE IF NOT EXISTS auth_tokens (

                id INTEGER PRIMARY KEY AUTOINCREMENT,

                user_id INTEGER NOT NULL,

                token_type TEXT NOT NULL
                    CHECK(token_type IN (
                        'email_verification',
                        'password_reset'
                    )),

                token_hash TEXT NOT NULL UNIQUE,

                expires_at TEXT NOT NULL,

                used_at TEXT,

                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (user_id)
                    REFERENCES users(id)
                    ON DELETE CASCADE

            )
        """)


        # ==========================================
        # V3 ACCOUNT INDEXES
        # ==========================================

        connection.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username
            ON users(username COLLATE NOCASE)
            WHERE username IS NOT NULL
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_auth_tokens_user
            ON auth_tokens(user_id, token_type, expires_at)
        """)


        # ==========================================
        # AUTHENTICATION SESSIONS
        # ==========================================

        connection.execute("""
            CREATE TABLE IF NOT EXISTS user_sessions (

                id INTEGER PRIMARY KEY AUTOINCREMENT,

                user_id INTEGER NOT NULL,

                token_hash TEXT NOT NULL UNIQUE,

                expires_at TEXT NOT NULL,

                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (user_id)
                    REFERENCES users(id)
                    ON DELETE CASCADE

            )
        """)

        # ==========================================
        # COMPLAINTS
        # ==========================================

        connection.execute("""
            CREATE TABLE IF NOT EXISTS complaints (

                id INTEGER PRIMARY KEY AUTOINCREMENT,

                reference TEXT NOT NULL UNIQUE,

                title TEXT NOT NULL,

                category TEXT NOT NULL,

                location TEXT NOT NULL,

                description TEXT NOT NULL,

                status TEXT NOT NULL DEFAULT 'Pending'
                    CHECK(status IN (
                        'Pending',
                        'In Progress',
                        'Resolved'
                    )),

                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP

            )
        """)

        # ==========================================
        # COMPLAINT TABLE MIGRATIONS
        # ==========================================

        existing_columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(complaints)"
            ).fetchall()
        }

        # Associate complaints with registered citizens.
        # Existing complaints remain unassigned.

        if "user_id" not in existing_columns:

            connection.execute("""
                ALTER TABLE complaints
                ADD COLUMN user_id INTEGER
                REFERENCES users(id)
                ON DELETE SET NULL
            """)

        new_columns = {

            "review_status": "TEXT NOT NULL DEFAULT 'Pending Review'",

            "department": "TEXT NOT NULL DEFAULT 'General Services'",

            "assigned_employee": "TEXT",

            "rejection_reason": "TEXT",

            "resolution_note": "TEXT",

            "updated_at": "TEXT",

            # Complaint coordinates. These are only ever set from a real
            # source: a map-picked point, stored coordinate text, or a
            # geocoding result. They are never invented.
            "latitude": "REAL",

            "longitude": "REAL",

            # Resolution level of the marker, e.g. coordinates, address,
            # street, locality, village, town, city, district.
            "location_accuracy": "TEXT",

            # Where the coordinates came from: map-picker,
            # stored-coordinates or nominatim.
            "location_source": "TEXT",

            "geocoded_at": "TEXT",

        }

        for name, definition in new_columns.items():

            if name not in existing_columns:

                connection.execute(
                    f"ALTER TABLE complaints ADD COLUMN "
                    f"{name} {definition}"
                )

        # ==========================================
        # GEOCODING CACHE
        # ==========================================
        #
        # Location text -> coordinates, so the same address is never sent
        # to the geocoding provider twice. Unresolved lookups are cached
        # too (with a timestamp) so failures are not retried in a loop.

        connection.execute("""
            CREATE TABLE IF NOT EXISTS geocode_cache (

                query_key TEXT PRIMARY KEY,

                latitude REAL,

                longitude REAL,

                accuracy TEXT,

                display_name TEXT,

                status TEXT NOT NULL DEFAULT 'resolved'
                    CHECK(status IN ('resolved', 'unresolved')),

                provider TEXT,

                fetched_at TEXT NOT NULL
                    DEFAULT CURRENT_TIMESTAMP

            )
        """)

        # ==========================================
        # AUTOMATIC DEPARTMENT ROUTING
        # ==========================================

        connection.execute("""
            UPDATE complaints

            SET department = CASE category

                WHEN 'Road Damage' THEN 'Public Works'

                WHEN 'Streetlight' THEN 'Electrical'

                WHEN 'Water Leakage' THEN 'Water Supply'

                WHEN 'Drainage' THEN 'Drainage'

                WHEN 'Garbage' THEN 'Sanitation'

                ELSE 'General Services'

            END

            WHERE department = 'General Services'
        """)

        # ==========================================
        # COMPLAINT TIMESTAMPS
        # ==========================================

        connection.execute("""
            UPDATE complaints

            SET updated_at = COALESCE(updated_at, created_at)
        """)

        # ==========================================
        # COMPLAINT HISTORY
        # ==========================================

        connection.execute("""
            CREATE TABLE IF NOT EXISTS complaint_updates (

                id INTEGER PRIMARY KEY AUTOINCREMENT,

                complaint_id INTEGER NOT NULL,

                actor_name TEXT NOT NULL,

                action TEXT NOT NULL,

                message TEXT NOT NULL,

                previous_status TEXT,

                new_status TEXT,

                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (complaint_id)
                    REFERENCES complaints(id)
                    ON DELETE CASCADE

            )
        """)

        # ==========================================
        # COMPLAINT EVIDENCE IMAGES
        # ==========================================

        connection.execute("""
            CREATE TABLE IF NOT EXISTS complaint_images (

                id INTEGER PRIMARY KEY AUTOINCREMENT,

                complaint_id INTEGER NOT NULL,

                stored_filename TEXT NOT NULL UNIQUE,

                original_filename TEXT,

                mime_type TEXT NOT NULL,

                file_size INTEGER NOT NULL,

                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

                FOREIGN KEY (complaint_id)
                    REFERENCES complaints(id)
                    ON DELETE CASCADE

            )
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_complaint_images
            ON complaint_images(complaint_id)
        """)

        # ==========================================
        # HISTORY TABLE MIGRATIONS
        # ==========================================

        history_columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(complaint_updates)"
            ).fetchall()
        }

        if "previous_status" not in history_columns:

            connection.execute("""
                ALTER TABLE complaint_updates
                ADD COLUMN previous_status TEXT
            """)

        if "new_status" not in history_columns:

            connection.execute("""
                ALTER TABLE complaint_updates
                ADD COLUMN new_status TEXT
            """)

        # ==========================================
        # RECOVER OLD STATUS TRANSITIONS
        # ==========================================

        connection.execute("""
            UPDATE complaint_updates

            SET previous_status = CASE action

                WHEN 'approve' THEN 'Pending Review'

                WHEN 'reject' THEN 'Pending Review'

                WHEN 'take' THEN 'Approved'

                WHEN 'update' THEN 'In Progress'

                WHEN 'resolve' THEN 'In Progress'

                ELSE previous_status

            END

            WHERE previous_status IS NULL
        """)

        connection.execute("""
            UPDATE complaint_updates

            SET new_status = CASE action

                WHEN 'approve' THEN 'Approved'

                WHEN 'reject' THEN 'Rejected'

                WHEN 'take' THEN 'In Progress'

                WHEN 'update' THEN 'In Progress'

                WHEN 'resolve' THEN 'Resolved'

                ELSE new_status

            END

            WHERE new_status IS NULL
        """)

        # ==========================================
        # BACKFILL OLD COMPLAINT SUBMISSIONS
        # ==========================================

        connection.execute("""
            INSERT INTO complaint_updates (

                complaint_id,

                actor_name,

                action,

                message,

                previous_status,

                new_status,

                created_at

            )

            SELECT

                c.id,

                'Citizen',

                'submitted',

                'Complaint submitted and routed to '
                    || c.department || '.',

                NULL,

                'Pending Review',

                c.created_at

            FROM complaints AS c

            WHERE NOT EXISTS (

                SELECT 1

                FROM complaint_updates AS u

                WHERE u.complaint_id = c.id

                  AND u.action = 'submitted'

            )
        """)

        # ==========================================
        # DATABASE INDEXES
        # ==========================================

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_complaints_user

            ON complaints(user_id)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_sessions_user

            ON user_sessions(user_id)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_complaint_review

            ON complaints(review_status, department)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_complaint_updates

            ON complaint_updates(complaint_id, created_at)
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_sessions_expiry

            ON user_sessions(expires_at)
        """)


# ==========================================
# DIRECT EXECUTION
# ==========================================

if __name__ == "__main__":

    initialize_database()

    print("CivicTrack database initialized successfully.")

    print(f"Database: {DATABASE_PATH}")

