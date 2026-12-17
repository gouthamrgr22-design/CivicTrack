import hashlib
import secrets
import sqlite3
import tempfile
import unittest

from pathlib import Path

import core.database as database

from services.auth_service import authenticate_user, verify_password

PASSWORD = "Legacy-Test-Password-2026!"


def legacy_scrypt_hash(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2 ** 17,
        r=8,
        p=1,
        maxmem=256 * 1024 * 1024,
        dklen=64,
    )
    return f"scrypt${2**17}${8}${1}${salt.hex()}${digest.hex()}"


class DatabaseMigrationTests(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        self.db_path = Path(self.temp_directory.name) / "legacy.db"
        database.DATABASE_PATH = self.db_path
        self.legacy_hash = legacy_scrypt_hash(PASSWORD)
        self._build_legacy_database()

    def tearDown(self):
        database.DATABASE_PATH = self.original_database_path
        self.temp_directory.cleanup()

    def _build_legacy_database(self):
        connection = sqlite3.connect(self.db_path)
        try:
            connection.executescript("""
                CREATE TABLE users (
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
                            'active', 'pending_approval', 'rejected',
                            'suspended')),
                    email_verified INTEGER NOT NULL DEFAULT 0
                        CHECK(email_verified IN (0, 1)),
                    department TEXT
                );

                CREATE UNIQUE INDEX idx_users_username
                    ON users(username COLLATE NOCASE)
                    WHERE username IS NOT NULL;

                CREATE TABLE complaints (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    reference TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    location TEXT NOT NULL,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'Pending'
                        CHECK(status IN ('Pending', 'In Progress', 'Resolved')),
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE complaint_updates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    complaint_id INTEGER NOT NULL,
                    actor_name TEXT NOT NULL,
                    action TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """)

            connection.execute(
                """
                INSERT INTO users (
                    full_name, email, password_hash, username,
                    role, account_status, email_verified, department,
                    created_at
                ) VALUES (?, ?, ?, ?, 'admin', 'active', 1, NULL,
                          '2026-01-02 03:04:05')
                """,
                ("Legacy Admin", "admin@legacy.test", self.legacy_hash,
                 "LegacyAdmin"),
            )
            connection.execute(
                """
                INSERT INTO users (
                    full_name, email, password_hash, username,
                    role, account_status, email_verified, department,
                    created_at
                ) VALUES (?, NULL, ?, ?, 'employee', 'active', 0,
                          'Electrical', '2026-01-03 04:05:06')
                """,
                ("Legacy Employee", self.legacy_hash, "LegacyEmployee"),
            )
            connection.execute(
                """
                INSERT INTO complaints (
                    reference, title, category, location, description,
                    status, created_at
                ) VALUES ('CT-LEGACY-1', 'Old road damage', 'Road Damage',
                          'Old Town', 'Preserved complaint', 'Pending',
                          '2026-01-05 06:07:08')
                """
            )
            connection.execute(
                """
                INSERT INTO complaints (
                    reference, title, category, location, description,
                    status, created_at
                ) VALUES ('CT-LEGACY-2', 'Old resolved issue', 'Garbage',
                          'Market', 'Another preserved complaint',
                          'Resolved', '2026-01-06 07:08:09')
                """
            )
            connection.execute(
                """
                INSERT INTO complaint_updates (
                    complaint_id, actor_name, action, message, created_at
                ) VALUES (1, 'Old Staff', 'approve', 'Approved earlier.',
                          '2026-01-07 08:09:10')
                """
            )
            connection.commit()
        finally:
            connection.close()

    def test_legacy_migration_preserves_data_backs_up_and_is_idempotent(self):
        database.initialize_database()

        backups = sorted(
            self.db_path.parent.glob("legacy.db.pre-migration-*")
        )
        self.assertEqual(len(backups), 1)

        # Backup contains the pre-migration data and old schema.
        backup = sqlite3.connect(backups[0])
        backup.row_factory = sqlite3.Row
        try:
            self.assertEqual(
                backup.execute("SELECT COUNT(*) FROM users").fetchone()[0],
                2,
            )
            self.assertEqual(
                backup.execute(
                    "SELECT COUNT(*) FROM complaints").fetchone()[0],
                2,
            )
            columns = {
                row["name"]
                for row in backup.execute("PRAGMA table_info(users)")
            }
            self.assertNotIn("normalized_username", columns)
        finally:
            backup.close()

        # Second run is idempotent and creates no additional backup.
        database.initialize_database()
        backups_after = sorted(
            self.db_path.parent.glob("legacy.db.pre-migration-*")
        )
        self.assertEqual(len(backups_after), 1)

        with database.get_connection() as connection:
            users = connection.execute(
                "SELECT * FROM users ORDER BY id"
            ).fetchall()
            self.assertEqual(len(users), 2)
            admin = users[0]
            employee = users[1]
            self.assertEqual(admin["username"], "LegacyAdmin")
            self.assertEqual(admin["email"], "admin@legacy.test")
            self.assertEqual(admin["role"], "admin")
            self.assertEqual(admin["account_status"], "active")
            self.assertEqual(admin["is_active"], 1)
            self.assertEqual(admin["normalized_username"], "legacyadmin")
            self.assertEqual(admin["password_hash"], self.legacy_hash)
            self.assertEqual(admin["updated_at"], admin["created_at"])
            self.assertEqual(employee["role"], "employee")
            self.assertEqual(employee["department"], "Electrical")
            self.assertEqual(employee["normalized_username"],
                             "legacyemployee")

            complaints = connection.execute(
                "SELECT * FROM complaints ORDER BY id"
            ).fetchall()
            self.assertEqual(len(complaints), 2)
            self.assertEqual(complaints[0]["reference"], "CT-LEGACY-1")
            self.assertEqual(complaints[0]["title"], "Old road damage")
            self.assertEqual(complaints[0]["description"],
                             "Preserved complaint")
            self.assertEqual(complaints[0]["department"], "Public Works")
            self.assertEqual(complaints[0]["user_id"], None)
            self.assertEqual(complaints[0]["review_status"],
                             "Pending Review")
            self.assertEqual(complaints[1]["reference"], "CT-LEGACY-2")
            self.assertEqual(complaints[1]["status"], "Resolved")

            updates = connection.execute(
                "SELECT * FROM complaint_updates ORDER BY id"
            ).fetchall()
            self.assertGreaterEqual(len(updates), 2)
            self.assertEqual(updates[0]["action"], "approve")
            self.assertEqual(updates[0]["message"], "Approved earlier.")
            self.assertEqual(updates[0]["previous_status"],
                             "Pending Review")
            self.assertEqual(updates[0]["new_status"], "Approved")
            submitted = [u for u in updates if u["action"] == "submitted"]
            self.assertEqual(len(submitted), 2)

            tables = {
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertTrue({
                "users", "login_attempts", "auth_tokens",
                "user_sessions", "complaints", "complaint_updates",
            }.issubset(tables))

            indexes = {
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index'"
                )
            }
            self.assertIn("idx_users_normalized_username", indexes)
            self.assertIn("idx_complaints_user", indexes)
            self.assertEqual(
                connection.execute("PRAGMA integrity_check").fetchone()[0],
                "ok",
            )
            self.assertEqual(
                connection.execute("PRAGMA foreign_key_check").fetchall(),
                [],
            )

        # Legacy credentials still work and the hash upgrades to Argon2id.
        user = authenticate_user("legacyadmin", PASSWORD)
        self.assertEqual(user["role"], "admin")
        with database.get_connection() as connection:
            upgraded = connection.execute(
                "SELECT password_hash FROM users WHERE username = ?",
                ("LegacyAdmin",),
            ).fetchone()["password_hash"]
        self.assertTrue(upgraded.startswith("$argon2id$"))
        self.assertTrue(verify_password(PASSWORD, upgraded))


if __name__ == "__main__":
    unittest.main()
