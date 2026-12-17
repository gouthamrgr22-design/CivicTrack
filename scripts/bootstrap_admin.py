"""Create the first CivicTrack administrator account.

Run from the project root:
    python scripts/bootstrap_admin.py

Refuses to create a second administrator if one already exists.
Employee accounts can be created with role='employee' via
create_privileged_account() for seeded/test data; public employee
registration stays pending admin approval.
"""

import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from core.database import get_connection, initialize_database  # noqa: E402
from services.auth_service import create_privileged_account  # noqa: E402


def main():
    initialize_database()

    with get_connection() as connection:
        existing = connection.execute(
            "SELECT COUNT(*) AS n FROM users WHERE role = 'admin'"
        ).fetchone()["n"]

    if existing:
        print("An administrator account already exists. Aborting.")
        return 1

    full_name = input("Administrator full name: ").strip()
    username = input("Administrator username: ").strip()
    password = getpass.getpass("Password: ")
    confirmation = getpass.getpass("Confirm password: ")

    if password != confirmation:
        print("Passwords do not match.")
        return 1

    try:
        user = create_privileged_account(
            full_name, username, password, role="admin"
        )
    except ValueError as error:
        print(f"Could not create administrator: {error}")
        return 1

    print(f"Administrator created: {user['username']} (id={user['id']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
