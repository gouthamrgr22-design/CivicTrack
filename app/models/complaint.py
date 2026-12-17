
"""
CivicTrack complaint model.
SQLite data access and employee workflow operations.
"""

import sqlite3
from uuid import uuid4

from core.database import get_connection


DEPARTMENT_BY_CATEGORY = {
    "Road Damage": "Public Works",
    "Streetlight": "Electrical",
    "Water Leakage": "Water Supply",
    "Drainage": "Drainage",
    "Garbage": "Sanitation",
    "Women's Safety": "Women Safety Cell",
    "Other": "General Services",
}

def get_public_status(complaint):

    if complaint["review_status"] == "Rejected":
        return "Rejected"

    if complaint["status"] == "Resolved":
        return "Resolved"

    if complaint["status"] == "In Progress":
        return "In Progress"

    if complaint["review_status"] == "Approved":
        return "Approved"

    return "Pending Review"


def _public_image(row):
    return {
        "id": row["id"],
        "filename": row["original_filename"] or "photo",
        "mime_type": row["mime_type"],
        "file_size": row["file_size"],
        "created_at": row["created_at"],
    }


def attach_complaint_images(connection, complaints):
    """Attach public image metadata to complaint dicts in place."""

    ids = sorted({
        int(complaint["id"])
        for complaint in complaints
        if complaint.get("id") is not None
    })

    if not ids:
        return

    placeholders = ",".join("?" for _ in ids)

    rows = connection.execute(f"""
        SELECT id, complaint_id, original_filename, mime_type,
               file_size, created_at
        FROM complaint_images
        WHERE complaint_id IN ({placeholders})
        ORDER BY id ASC
    """, ids).fetchall()

    grouped = {complaint_id: [] for complaint_id in ids}

    for row in rows:
        grouped[row["complaint_id"]].append(_public_image(row))

    for complaint in complaints:
        complaint["images"] = grouped.get(
            int(complaint["id"]), []
        )


def get_complaint_image(reference, image_id):
    """Internal image row for access checks and file serving."""

    if not isinstance(reference, str) or not reference.strip():
        return None

    if isinstance(image_id, bool) or not isinstance(image_id, int) \
            or image_id <= 0:
        return None

    with get_connection() as connection:
        row = connection.execute("""
            SELECT
                i.id,
                i.stored_filename,
                i.original_filename,
                i.mime_type,
                i.file_size,
                c.reference,
                c.user_id,
                c.department
            FROM complaint_images AS i
            JOIN complaints AS c ON c.id = i.complaint_id
            WHERE c.reference = ? AND i.id = ?
        """, (reference.strip(), image_id)).fetchone()

        return dict(row) if row is not None else None



def create_complaint(data, user_id=None, images=None):

    if user_id is not None:
        if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
            raise ValueError("Invalid citizen account.")

    reference = f"CT-{uuid4().hex[:12].upper()}"

    department = DEPARTMENT_BY_CATEGORY.get(
        data["category"],
        "General Services",
    )

    latitude = data.get("latitude")
    longitude = data.get("longitude")

    with get_connection() as connection:

        cursor = connection.execute("""
            INSERT INTO complaints (
                reference,
                title,
                category,
                location,
                description,
                department,
                user_id,
                latitude,
                longitude,
                location_accuracy,
                location_source,
                geocoded_at
            )
            VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                CASE WHEN ? IS NOT NULL THEN CURRENT_TIMESTAMP ELSE NULL END
            )
        """, (
            reference,
            data["title"],
            data["category"],
            data["location"],
            data["description"],
            department,
            user_id,
            latitude,
            longitude,
            data.get("location_accuracy"),
            data.get("location_source"),
            latitude,
        ))

        connection.execute("""
            INSERT INTO complaint_updates (
                complaint_id,
                actor_name,
                action,
                message,
                previous_status,
                new_status
            )
            VALUES (?, 'Citizen', 'submitted', ?, NULL, 'Pending Review')
        """, (
            cursor.lastrowid,
            f"Complaint submitted and routed to {department}.",
        ))

        for image in images or []:
            connection.execute("""
                INSERT INTO complaint_images (
                    complaint_id,
                    stored_filename,
                    original_filename,
                    mime_type,
                    file_size
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                cursor.lastrowid,
                image["stored_filename"],
                image["original_filename"],
                image["mime_type"],
                image["file_size"],
            ))

        row = connection.execute(
            "SELECT * FROM complaints WHERE id = ?",
            (cursor.lastrowid,),
        ).fetchone()

        complaint = dict(row)
        complaint.pop("user_id", None)
        attach_complaint_images(connection, [complaint])

        return complaint


def get_all_complaints():

    with get_connection() as connection:

        rows = connection.execute("""
            SELECT *
            FROM complaints
            ORDER BY id DESC
        """).fetchall()

        results = []
        public_results = []

        for row in rows:

            is_guest = row["user_id"] is None

            complaint = dict(row)
            complaint.pop("user_id", None)

            complaint["status"] = get_public_status(
                complaint
            )

            results.append(complaint)

            if is_guest:
                public_results.append(complaint)

        # Evidence for account-owned complaints stays behind the
        # ownership-checked image endpoint; guest complaints are public.
        attach_complaint_images(connection, public_results)

        return results


def get_user_complaints(user_id):

    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise ValueError("Invalid citizen account.")

    with get_connection() as connection:

        rows = connection.execute("""
            SELECT *
            FROM complaints
            WHERE user_id = ?
            ORDER BY id DESC
        """, (user_id,)).fetchall()

        results = []

        for row in rows:

            complaint = dict(row)
            complaint.pop("user_id", None)

            complaint["status"] = get_public_status(
                complaint
            )

            results.append(complaint)

        attach_complaint_images(connection, results)

        return results







def get_user_complaint(user_id, complaint_id):
    """One private complaint owned by user_id, or None (also when the
    complaint belongs to somebody else — never leak existence)."""

    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise ValueError("Invalid citizen account.")

    if isinstance(complaint_id, bool) or not isinstance(complaint_id, int) \
            or complaint_id <= 0:
        return None

    with get_connection() as connection:
        row = connection.execute("""
            SELECT *
            FROM complaints
            WHERE id = ? AND user_id = ?
        """, (complaint_id, user_id)).fetchone()

        if row is None:
            return None

        complaint = dict(row)
        complaint.pop("user_id", None)
        complaint["status"] = get_public_status(complaint)
        attach_complaint_images(connection, [complaint])
        return complaint


def get_user_complaint_updates(user_id, complaint_id):
    """Activity history for one complaint owned by user_id.

    Returns None when the complaint does not exist or belongs to another
    citizen, so the caller can answer 404 without leaking existence.
    """

    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise ValueError("Invalid citizen account.")

    if isinstance(complaint_id, bool) or not isinstance(complaint_id, int) \
            or complaint_id <= 0:
        return None

    with get_connection() as connection:
        owned = connection.execute("""
            SELECT id
            FROM complaints
            WHERE id = ? AND user_id = ?
        """, (complaint_id, user_id)).fetchone()

        if owned is None:
            return None

        rows = connection.execute("""
            SELECT
                actor_name,
                action,
                message,
                previous_status,
                new_status,
                created_at

            FROM complaint_updates

            WHERE complaint_id = ?

            ORDER BY id ASC
        """, (complaint_id,)).fetchall()

        return [dict(row) for row in rows]


def get_complaint_statistics():

    with get_connection() as connection:

        row = connection.execute("""
            SELECT
                COUNT(*) AS total,

                SUM(
                    CASE WHEN review_status = 'Pending Review'
                    THEN 1 ELSE 0 END
                ) AS pending,

                SUM(
                    CASE WHEN status = 'Resolved'
                    THEN 1 ELSE 0 END
                ) AS resolved

            FROM complaints
        """).fetchone()

        return {
            "total": row["total"],
            "pending": row["pending"] or 0,
            "resolved": row["resolved"] or 0,
        }



def get_employee_dashboard(department):

    with get_connection() as connection:

        if department == "ALL":

            rows = connection.execute("""
                SELECT *
                FROM complaints
                ORDER BY id DESC
            """).fetchall()

            statistics = connection.execute("""
                SELECT
                    COUNT(*) AS total,

                    SUM(CASE
                        WHEN review_status = 'Pending Review'
                        THEN 1 ELSE 0 END
                    ) AS pending,

                    SUM(CASE
                        WHEN review_status = 'Approved'
                        THEN 1 ELSE 0 END
                    ) AS approved,

                    SUM(CASE
                        WHEN review_status = 'Rejected'
                        THEN 1 ELSE 0 END
                    ) AS rejected,

                    SUM(CASE
                        WHEN status = 'In Progress'
                        THEN 1 ELSE 0 END
                    ) AS in_progress,

                    SUM(CASE
                        WHEN status = 'Resolved'
                        THEN 1 ELSE 0 END
                    ) AS resolved

                FROM complaints
            """).fetchone()

        else:

            rows = connection.execute("""
                SELECT *
                FROM complaints
                WHERE department = ?
                ORDER BY id DESC
            """, (department,)).fetchall()

            statistics = connection.execute("""
                SELECT
                    COUNT(*) AS total,

                    SUM(CASE
                        WHEN review_status = 'Pending Review'
                        THEN 1 ELSE 0 END
                    ) AS pending,

                    SUM(CASE
                        WHEN review_status = 'Approved'
                        THEN 1 ELSE 0 END
                    ) AS approved,

                    SUM(CASE
                        WHEN review_status = 'Rejected'
                        THEN 1 ELSE 0 END
                    ) AS rejected,

                    SUM(CASE
                        WHEN status = 'In Progress'
                        THEN 1 ELSE 0 END
                    ) AS in_progress,

                    SUM(CASE
                        WHEN status = 'Resolved'
                        THEN 1 ELSE 0 END
                    ) AS resolved

                FROM complaints
                WHERE department = ?
            """, (department,)).fetchone()

        employee_complaints = []
        for row in rows:
            item = dict(row)
            item.pop("user_id", None)
            employee_complaints.append(item)

        attach_complaint_images(connection, employee_complaints)

        return {
            "complaints": employee_complaints,
            "statistics": {
                key: statistics[key] or 0
                for key in (
                    "total",
                    "pending",
                    "approved",
                    "rejected",
                    "in_progress",
                    "resolved",
                )
            },
        }


def get_complaint_updates(complaint_id, department):

    with get_connection() as connection:

        if department == "ALL":

            complaint = connection.execute("""
                SELECT id
                FROM complaints
                WHERE id = ?
            """, (complaint_id,)).fetchone()

        else:

            complaint = connection.execute("""
                SELECT id
                FROM complaints
                WHERE id = ? AND department = ?
            """, (complaint_id, department)).fetchone()

        if complaint is None:
            raise LookupError("Complaint not found.")

        rows = connection.execute("""
            SELECT
                actor_name,
                action,
                message,
                previous_status,
                new_status,
                created_at

            FROM complaint_updates

            WHERE complaint_id = ?

            ORDER BY id ASC
        """, (complaint_id,)).fetchall()

        return [dict(row) for row in rows]


def get_public_complaint_tracking(reference):

    with get_connection() as connection:

        row = connection.execute("""
            SELECT
                id,
                reference,
                title,
                category,
                location,
                description,
                status,
                review_status,
                department,
                rejection_reason,
                resolution_note,
                created_at,
                updated_at,
                user_id

            FROM complaints

            WHERE reference = ?
        """, (reference,)).fetchone()

        if row is None:
            return None

        is_guest = row["user_id"] is None

        complaint = dict(row)
        complaint.pop("user_id", None)

        # Calculate the status displayed to citizens.
        complaint["status"] = get_public_status(complaint)

        if is_guest:
            attach_complaint_images(connection, [complaint])

        updates = connection.execute("""
            SELECT
                actor_name,
                action,
                message,
                previous_status,
                new_status,
                created_at

            FROM complaint_updates

            WHERE complaint_id = ?

            ORDER BY id ASC
        """, (complaint["id"],)).fetchall()

        return {
            "complaint": complaint,
            "updates": [dict(update) for update in updates],
        }


def perform_employee_action(
    complaint_id,
    action,
    employee_name,
    department,
    message="",
):

    with get_connection() as connection:

        complaint = connection.execute("""
            SELECT *
            FROM complaints
            WHERE id = ?
        """, (complaint_id,)).fetchone()

        if complaint is None:
            raise LookupError("Complaint not found.")

      
        if department != "ALL" and complaint["department"] != department:
            raise PermissionError(
                "This complaint belongs to another department."
            )
 

        review = complaint["review_status"]
        work_status = complaint["status"]
        assigned = complaint["assigned_employee"]

        message = message.strip()

        if action == "approve":

            if review != "Pending Review":
                raise ValueError("Complaint is not awaiting review.")

            connection.execute("""
                UPDATE complaints
                SET review_status = 'Approved',
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (complaint_id,))

            message = "Complaint approved for action."

        elif action == "reject":

            if review != "Pending Review":
                raise ValueError("Complaint is not awaiting review.")

            if not message:
                raise ValueError("A rejection reason is required.")

            connection.execute("""
                UPDATE complaints
                SET review_status = 'Rejected',
                    rejection_reason = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (message, complaint_id))

        elif action == "take":

            if review != "Approved":
                raise ValueError("Approve the complaint before taking it.")

            if assigned:
                raise ValueError("Complaint is already assigned.")

            connection.execute("""
                UPDATE complaints
                SET assigned_employee = ?,
                    status = 'In Progress',
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (employee_name, complaint_id))

            message = "Employee accepted responsibility for this complaint."

        elif action == "update":

            if work_status != "In Progress":
                raise ValueError("Complaint is not in progress.")

            if assigned != employee_name and department != "ALL":
                raise PermissionError("This complaint is not assigned to you.")

            if not message:
                raise ValueError("Enter a progress update.")

            connection.execute("""
                UPDATE complaints
                SET updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (complaint_id,))

        elif action == "resolve":

            if work_status != "In Progress":
                raise ValueError("Complaint must be in progress first.")

            if assigned != employee_name and department != "ALL":
                raise PermissionError("This complaint is not assigned to you.")

            if not message:
                raise ValueError("A resolution report is required.")

            connection.execute("""
                UPDATE complaints
                SET status = 'Resolved',
                    resolution_note = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (message, complaint_id))

        else:
            raise ValueError("Unknown employee action.")

        status_transitions = {
            "approve": ("Pending Review", "Approved"),
            "reject": ("Pending Review", "Rejected"),
            "take": ("Approved", "In Progress"),
            "update": ("In Progress", "In Progress"),
            "resolve": ("In Progress", "Resolved"),
        }
        previous_status, new_status = status_transitions[action]

        connection.execute("""
            INSERT INTO complaint_updates (
                complaint_id,
                actor_name,
                action,
                message,
                previous_status,
                new_status
            )
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            complaint_id,
            employee_name,
            action,
            message,
            previous_status,
            new_status,
        ))

        updated = connection.execute("""
            SELECT *
            FROM complaints
            WHERE id = ?
        """, (complaint_id,)).fetchone()

        result = dict(updated)
        result.pop("user_id", None)
        return result

