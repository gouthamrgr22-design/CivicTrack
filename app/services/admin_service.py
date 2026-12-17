"""
CivicTrack admin service.

Administrator-only data: employee accounts (for approval) and a
complaint overview. Never exposes password hashes.
"""

from datetime import datetime, timezone

from core.database import get_connection
from models.complaint import attach_complaint_images


def _employee_public(row):
    return {
        "id": row["id"],
        "full_name": row["full_name"],
        "username": row["username"],
        "role": row["role"],
        "account_status": row["account_status"],
        "is_active": bool(row["is_active"]) if "is_active" in row.keys() else row["account_status"] == "active",
        "email_verified": bool(row["email_verified"]) if "email_verified" in row.keys() else False,
        "department": row["department"],
        "created_at": row["created_at"],
    }


def get_admin_overview():
    with get_connection() as connection:
        employees = [
            _employee_public(row)
            for row in connection.execute("""
                SELECT id, full_name, username, role, account_status,
                       is_active, email_verified, department, created_at
                FROM users
                WHERE role = 'employee'
                ORDER BY created_at DESC, id DESC
            """).fetchall()
        ]

        recent = []
        for row in connection.execute("""
            SELECT id, reference, title, category, location, department,
                   status, review_status, created_at
            FROM complaints
            ORDER BY id DESC
            LIMIT 50
        """).fetchall():
            recent.append(dict(row))

        attach_complaint_images(connection, recent)

        emp_stats_row = connection.execute("""
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN account_status = 'pending_approval' THEN 1 ELSE 0 END) AS pending,
                SUM(CASE WHEN account_status = 'active' THEN 1 ELSE 0 END) AS active,
                SUM(CASE WHEN account_status = 'rejected' THEN 1 ELSE 0 END) AS rejected
            FROM users WHERE role = 'employee'
        """).fetchone()

        comp_stats_row = connection.execute("""
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN review_status = 'Pending Review' THEN 1 ELSE 0 END) AS pending_review,
                SUM(CASE WHEN status = 'In Progress' THEN 1 ELSE 0 END) AS in_progress,
                SUM(CASE WHEN status = 'Resolved' THEN 1 ELSE 0 END) AS resolved
            FROM complaints
        """).fetchone()

    return {
        "employees": employees,
        "recent_complaints": recent,
        "employee_statistics": {
            "total": emp_stats_row["total"] or 0,
            "pending": emp_stats_row["pending"] or 0,
            "active": emp_stats_row["active"] or 0,
            "rejected": emp_stats_row["rejected"] or 0,
        },
        "complaint_statistics": {
            "total": comp_stats_row["total"] or 0,
            "pending_review": comp_stats_row["pending_review"] or 0,
            "in_progress": comp_stats_row["in_progress"] or 0,
            "resolved": comp_stats_row["resolved"] or 0,
        },
    }


def decide_employee(employee_id, action):
    """Approve (activate) or reject a pending employee account."""

    if action not in ("approve", "reject"):
        raise ValueError("Unknown decision.")
    if isinstance(employee_id, bool) or not isinstance(employee_id, int) \
            or employee_id <= 0:
        raise ValueError("Invalid employee ID.")

    new_status = "active" if action == "approve" else "rejected"
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    with get_connection() as connection:
        user = connection.execute(
            "SELECT * FROM users WHERE id = ? AND role = 'employee'",
            (employee_id,),
        ).fetchone()

        if user is None:
            raise LookupError("Employee not found.")

        if user["account_status"] != "pending_approval":
            raise ValueError("Employee is not awaiting approval.")

        connection.execute("""
            UPDATE users
            SET account_status = ?, is_active = ?, updated_at = ?
            WHERE id = ?
        """, (new_status, 1 if new_status == "active" else 0, now,
              employee_id))

        updated = connection.execute(
            "SELECT * FROM users WHERE id = ?", (employee_id,)
        ).fetchone()

    return _employee_public(updated)
