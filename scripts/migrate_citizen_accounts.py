

import hashlib
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

DB = Path("data/civictrack.db")
STAMP = datetime.now().strftime("%Y%m%d-%H%M%S")
BACKUP = DB.with_name(f"civictrack.db.pre-migration-{STAMP}")

if not DB.exists():
    raise SystemExit("Database not found. Aborting.")

# Preserve the database before any schema changes.
shutil.copy2(DB, BACKUP)

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

backup_hash = digest(BACKUP)

print("Backup:", BACKUP)
print("Backup SHA256:", backup_hash)

db = sqlite3.connect(DB, isolation_level=None)
db.execute("PRAGMA foreign_keys = OFF")

try:
    db.execute("BEGIN IMMEDIATE")

    # This migration is deliberately restricted to the known empty
    # users table. Never silently migrate unexpected account data.
    user_count = db.execute(
        "SELECT COUNT(*) FROM users"
    ).fetchone()[0]

    if user_count != 0:
        raise RuntimeError(
            f"Expected 0 users, found {user_count}. Aborting."
        )

    triggers = db.execute("""
        SELECT name
        FROM sqlite_master
        WHERE type = 'trigger'
          AND tbl_name = 'users'
    """).fetchall()

    if triggers:
        raise RuntimeError(
            f"Unexpected users triggers: {triggers}"
        )

    columns = {
        row[1]
        for row in db.execute("PRAGMA table_info(users)")
    }

    expected = {
        "id", "full_name", "email", "password_hash",
        "created_at", "username", "role",
        "account_status", "email_verified", "department"
    }

    if columns != expected:
        raise RuntimeError(
            f"Unexpected users columns: {columns}"
        )

    custom_indexes = {
        row[0]
        for row in db.execute("""
            SELECT name
            FROM sqlite_master
            WHERE type = 'index'
              AND tbl_name = 'users'
              AND sql IS NOT NULL
        """)
    }

    if custom_indexes != {"idx_users_username"}:
        raise RuntimeError(
            f"Unexpected users indexes: {custom_indexes}"
        )

    # Create the replacement table. Email is now optional.
    db.execute("""
        CREATE TABLE users_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            email TEXT UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            username TEXT,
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
            department TEXT
        )
    """)

    # Copy every existing account column.
    db.execute("""
        INSERT INTO users_new (
            id, full_name, email, password_hash, created_at,
            username, role, account_status, email_verified,
            department
        )
        SELECT
            id, full_name, email, password_hash, created_at,
            username, role, account_status, email_verified,
            department
        FROM users
    """)

    db.execute("DROP TABLE users")
    db.execute("ALTER TABLE users_new RENAME TO users")

    # Restore the username uniqueness constraint.
    db.execute("""
        CREATE UNIQUE INDEX idx_users_username
        ON users(username COLLATE NOCASE)
        WHERE username IS NOT NULL
    """)

    # Check database integrity before committing.
    integrity = db.execute(
        "PRAGMA integrity_check"
    ).fetchone()[0]

    foreign_key_errors = db.execute(
        "PRAGMA foreign_key_check"
    ).fetchall()

    if integrity != "ok":
        raise RuntimeError(f"Integrity check failed: {integrity}")

    if foreign_key_errors:
        raise RuntimeError(
            f"Foreign key violations: {foreign_key_errors}"
        )

    db.execute("COMMIT")

except Exception:
    if db.in_transaction:
        db.execute("ROLLBACK")
    print("MIGRATION FAILED. Transaction rolled back.")
    raise

finally:
    db.execute("PRAGMA foreign_keys = ON")
    db.close()

# Reopen and verify the committed database.
check = sqlite3.connect(DB)

print("\nMIGRATION VERIFICATION")
print("Integrity:", check.execute(
    "PRAGMA integrity_check"
).fetchone()[0])

print("Foreign keys:", check.execute(
    "PRAGMA foreign_key_check"
).fetchall())

print("Complaints:", check.execute(
    "SELECT COUNT(*) FROM complaints"
).fetchone()[0])

print("Users:", check.execute(
    "SELECT COUNT(*) FROM users"
).fetchone()[0])

print("\nNew users schema:")
print(check.execute("""
    SELECT sql
    FROM sqlite_master
    WHERE type = 'table' AND name = 'users'
""").fetchone()[0])

check.close()

print("\nMigration completed.")
print("Backup SHA256 unchanged:", digest(BACKUP) == backup_hash)
