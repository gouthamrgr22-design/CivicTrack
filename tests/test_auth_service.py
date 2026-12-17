import hashlib
import tempfile
import unittest

from pathlib import Path

import core.database as database

from services.auth_service import (
    TooManyAttemptsError,
    authenticate_user,
    create_privileged_account,
    create_session,
    get_session_user,
    hash_password,
    register_account,
    revoke_session,
    verify_password,
)

PASSWORD = "Secure-Test-Password-2026!"


def payload(username="testuser", **overrides):
    data = {
        "full_name": "Test User",
        "username": username,
        "password": PASSWORD,
        "confirm_password": PASSWORD,
    }
    data.update(overrides)
    return data


class AuthenticationServiceTests(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = (
            Path(self.temp_directory.name) / "test.db"
        )
        database.initialize_database()

    def tearDown(self):
        database.DATABASE_PATH = self.original_database_path
        self.temp_directory.cleanup()

    # 1. Successful registration
    def test_successful_registration(self):
        user = register_account(payload())
        self.assertEqual(user["role"], "citizen")
        self.assertEqual(user["account_status"], "active")
        self.assertTrue(user["is_active"])
        self.assertNotIn("password_hash", user)
        with database.get_connection() as connection:
            row = connection.execute(
                "SELECT password_hash, normalized_username FROM users WHERE id = ?",
                (user["id"],),
            ).fetchone()
        self.assertTrue(row["password_hash"].startswith("$argon2id$"))
        self.assertNotIn(PASSWORD, row["password_hash"])
        self.assertEqual(row["normalized_username"], "testuser")

    # 2/3. Duplicate + case-insensitive uniqueness
    def test_duplicate_and_case_insensitive_username_rejected(self):
        register_account(payload(username="Alice"))
        for variant in ("Alice", "ALICE", "alice"):
            with self.assertRaises(ValueError):
                register_account(payload(username=variant))

    def test_password_mismatch_and_weak_passwords_rejected(self):
        with self.assertRaises(ValueError):
            register_account(payload(confirm_password="Different-1234!"))
        with self.assertRaises(ValueError):
            register_account(payload(password="short1", confirm_password="short1"))
        with self.assertRaises(ValueError):
            register_account(payload(password="onlyletterslong",
                                     confirm_password="onlyletterslong"))
        with self.assertRaises(ValueError):
            register_account(payload(username="samepass1",
                                     password="samepass1x"[:9] + "1",
                                     confirm_password="samepass1x"[:9] + "1"))

    def test_admin_cannot_self_register_and_employee_pending(self):
        with self.assertRaises(ValueError):
            register_account(payload(role="admin"))
        employee = register_account(payload(
            username="employee1", role="employee",
            department="Public Works"))
        self.assertEqual(employee["account_status"], "pending_approval")
        self.assertFalse(employee["is_active"])
        with self.assertRaises(PermissionError):
            authenticate_user("employee1", PASSWORD)

    def test_hash_formats_verify(self):
        argon = hash_password(PASSWORD)
        self.assertTrue(argon.startswith("$argon2id$"))
        self.assertTrue(verify_password(PASSWORD, argon))
        self.assertFalse(verify_password("wrong-password-1", argon))
        # Legacy scrypt hash still verifies.
        import hashlib as hl
        import secrets
        salt = secrets.token_bytes(16)
        digest = hl.scrypt(PASSWORD.encode(), salt=salt, n=2 ** 17, r=8,
                            p=1, maxmem=256 * 1024 * 1024, dklen=64)
        legacy = f"scrypt${2**17}$8$1${salt.hex()}${digest.hex()}"
        self.assertTrue(verify_password(PASSWORD, legacy))

    # 4/5/6. Login success/failures do not reveal account existence
    def test_login_success_and_failures(self):
        user = register_account(payload(username="BobUser"))
        self.assertEqual(
            authenticate_user("bobuser", PASSWORD)["id"], user["id"])
        for identifier, pw in (("BobUser", "Wrong-Password-1!"),
                               ("nosuchuser", PASSWORD)):
            with self.assertRaises(ValueError) as ctx:
                authenticate_user(identifier, pw)
            self.assertEqual(str(ctx.exception),
                             "Invalid username or password.")

    def test_login_rate_limiting(self):
        register_account(payload(username="limited"))
        for _ in range(5):
            with self.assertRaises(ValueError):
                authenticate_user("limited", "Wrong-Password-1!",
                                  ip_address="203.0.113.9")
        with self.assertRaises(TooManyAttemptsError):
            authenticate_user("limited", PASSWORD,
                              ip_address="203.0.113.9")

    # 7/8. Logout + session expiration
    def test_session_lifecycle_and_expiry(self):
        user = register_account(payload(username="sessionuser"))
        token = create_session(user["id"])
        self.assertEqual(get_session_user(token)["id"], user["id"])
        with database.get_connection() as connection:
            stored = connection.execute(
                "SELECT token_hash FROM user_sessions WHERE user_id = ?",
                (user["id"],)).fetchone()["token_hash"]
        self.assertEqual(stored, hashlib.sha256(token.encode()).hexdigest())
        self.assertTrue(revoke_session(token))
        self.assertIsNone(get_session_user(token))

        token2 = create_session(user["id"])
        with database.get_connection() as connection:
            connection.execute(
                "UPDATE user_sessions SET expires_at = '2000-01-01 00:00:00'")
        self.assertIsNone(get_session_user(token2))

    # 12. Privileged accounts (admin/employee creation path)
    def test_privileged_account_creation(self):
        admin = create_privileged_account(
            "Admin One", "AdminUser", PASSWORD, role="admin")
        self.assertEqual(admin["role"], "admin")
        self.assertEqual(
            authenticate_user("adminuser", PASSWORD)["id"], admin["id"])
        with self.assertRaises(ValueError):
            create_privileged_account(
                "Dup", "ADMINUSER", PASSWORD, role="admin")

    def test_registration_validation_server_side(self):
        # The simple citizen flow needs no confirmation field.
        data = payload(username="noconfirm")
        del data["confirm_password"]
        user = register_account(data)
        self.assertEqual(user["role"], "citizen")

        # If a confirmation is supplied it must match.
        mismatch = payload(username="mismatch")
        mismatch["confirm_password"] = "Different-Password-123!"
        with self.assertRaises(ValueError):
            register_account(mismatch)

        for field, value in (
            ("full_name", " "),
            ("username", "a"),
            ("password", "weakpass"),
        ):
            bad = payload(username="fieldcheck")
            bad[field] = value
            bad["confirm_password"] = bad["password"]
            with self.assertRaises(ValueError):
                register_account(bad)

    def test_legacy_scrypt_login_upgrades_to_argon2id(self):
        import secrets
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(
            PASSWORD.encode(), salt=salt, n=2 ** 17, r=8, p=1,
            maxmem=256 * 1024 * 1024, dklen=64)
        legacy = f"scrypt${2**17}$8$1${salt.hex()}${digest.hex()}"
        with database.get_connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO users (
                    full_name, password_hash, username,
                    normalized_username, role, account_status,
                    is_active, created_at, updated_at
                )
                VALUES ('Legacy User', ?, 'LegacyUser', 'legacyuser',
                        'citizen', 'active', 1,
                        '2026-01-01 00:00:00', '2026-01-01 00:00:00')
                """,
                (legacy,),
            )
            user_id = cursor.lastrowid
        result = authenticate_user("legacyuser", PASSWORD)
        self.assertEqual(result["id"], user_id)
        with database.get_connection() as connection:
            upgraded = connection.execute(
                "SELECT password_hash FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()["password_hash"]
        self.assertTrue(upgraded.startswith("$argon2id$"))
        self.assertTrue(verify_password(PASSWORD, upgraded))

    def test_successful_login_clears_previous_failures(self):
        register_account(payload(username="resetuser"))
        ip = "198.51.100.7"
        for _ in range(4):
            with self.assertRaises(ValueError):
                authenticate_user("resetuser", "Wrong-Password-1!",
                                  ip_address=ip)
        self.assertEqual(
            authenticate_user("resetuser", PASSWORD, ip_address=ip)["role"],
            "citizen")
        for _ in range(4):
            with self.assertRaises(ValueError):
                authenticate_user("resetuser", "Wrong-Password-1!",
                                  ip_address=ip)
        self.assertEqual(
            authenticate_user("resetuser", PASSWORD, ip_address=ip)["role"],
            "citizen")


if __name__ == "__main__":
    unittest.main()
