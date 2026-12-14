"""Create 15 realistic CivicTrack demo complaints."""

from __future__ import annotations

import sqlite3
import sys
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"

sys.path.insert(0, str(APP))

from core.database import DATABASE_PATH, get_connection, initialize_database
from services.complaint_service import submit_complaint, employee_action


EMPLOYEE = "CivicTrack Employee"
DEPARTMENT = "ALL"

COMPLAINTS = [
    {
        "title": "[CT-DEMO-01] Deep pothole on main road",
        "category": "Road Damage",
        "location": "BTM Layout, 2nd Stage, Bengaluru",
        "description": "A large pothole has developed near the bus stop. Vehicles are swerving to avoid it, creating a traffic hazard.",
        "outcome": "resolved",
        "progress": "The location was inspected and repair work was scheduled.",
        "resolution": "The damaged road section was filled, levelled and inspected. The road is now safe for regular traffic.",
    },
    {
        "title": "[CT-DEMO-02] Streetlight not working",
        "category": "Streetlight",
        "location": "Jayanagar 4th Block, Bengaluru",
        "description": "Two streetlights along the residential road have stopped working, leaving the area poorly lit at night.",
        "outcome": "resolved",
        "progress": "The electrical team inspected the poles and identified a wiring fault.",
        "resolution": "The faulty wiring was replaced and both streetlights are functioning.",
    },
    {
        "title": "[CT-DEMO-03] Water leakage near apartments",
        "category": "Water Leakage",
        "location": "JP Nagar 7th Phase, Bengaluru",
        "description": "A continuous water leak from a roadside supply pipe is wasting water and flooding part of the footpath.",
        "outcome": "resolved",
        "progress": "The maintenance team located the damaged pipe section.",
        "resolution": "The damaged pipe joint was replaced and the water supply was tested successfully.",
    },
    {
        "title": "[CT-DEMO-04] Blocked public drainage",
        "category": "Drainage",
        "location": "Vijayanagar, Bengaluru",
        "description": "A roadside drain is blocked with accumulated waste. Water is collecting on the road after rainfall.",
        "outcome": "resolved",
        "progress": "The drainage team inspected the blockage and arranged cleaning.",
        "resolution": "The drain was cleared and water flow was restored.",
    },
    {
        "title": "[CT-DEMO-05] Garbage overflowing",
        "category": "Garbage",
        "location": "Rajajinagar 2nd Block, Bengaluru",
        "description": "A public waste collection point has overflowed. Waste is spreading onto the nearby footpath.",
        "outcome": "resolved",
        "progress": "The sanitation team confirmed the collection point required immediate cleaning.",
        "resolution": "Accumulated waste was removed and the collection point was cleaned.",
    },
    {
        "title": "[CT-DEMO-06] Damaged road surface",
        "category": "Road Damage",
        "location": "Banashankari 3rd Stage, Bengaluru",
        "description": "The road surface has several cracks and damaged patches that make two-wheeler travel difficult.",
        "outcome": "in_progress",
        "progress": "An inspection has been completed. Repair materials are being arranged.",
    },
    {
        "title": "[CT-DEMO-07] Dark pedestrian pathway",
        "category": "Streetlight",
        "location": "Malleshwaram, Bengaluru",
        "description": "The pedestrian pathway has a non-functional streetlight. Residents have reported poor visibility after sunset.",
        "outcome": "in_progress",
        "progress": "The electrical department has assigned an inspection and is checking the power connection.",
    },
    {
        "title": "[CT-DEMO-08] Low water pressure",
        "category": "Water Leakage",
        "location": "Kengeri, Bengaluru",
        "description": "Several houses in the area are experiencing unusually low water pressure. The supply line needs inspection.",
        "outcome": "approved",
    },
    {
        "title": "[CT-DEMO-09] Duplicate road damage report",
        "category": "Road Damage",
        "location": "BTM Layout, Bengaluru",
        "description": "This demonstration report duplicates an already registered road damage issue.",
        "outcome": "rejected",
        "reason": "This report duplicates an existing complaint for the same location. Please follow the existing complaint reference.",
    },
    {
        "title": "[CT-DEMO-10] Incorrect streetlight location",
        "category": "Streetlight",
        "location": "Demo Location, Bengaluru",
        "description": "The submitted location does not identify a verifiable streetlight or public road.",
        "outcome": "rejected",
        "reason": "The reported location could not be verified. Please submit a complaint with a clear public location.",
    },
    {
        "title": "[CT-DEMO-11] Private property water issue",
        "category": "Water Leakage",
        "location": "Whitefield, Bengaluru",
        "description": "A water leak has been reported inside a private building rather than in public infrastructure.",
        "outcome": "rejected",
        "reason": "The reported issue appears to be within private property and is outside this public civic service's scope.",
    },
    {
        "title": "[CT-DEMO-12] Unverified drainage complaint",
        "category": "Drainage",
        "location": "Electronic City, Bengaluru",
        "description": "The report does not provide enough information to identify the affected drain.",
        "outcome": "rejected",
        "reason": "The reported drainage issue could not be verified with the supplied details. Please provide a more precise location.",
    },
    {
        "title": "[CT-DEMO-13] Non-civic service request",
        "category": "Other",
        "location": "Indiranagar, Bengaluru",
        "description": "A request for a personal household service has been submitted through the public civic complaint portal.",
        "outcome": "rejected",
        "reason": "This request does not concern a public civic service or municipal infrastructure.",
    },
    {
        "title": "[CT-DEMO-14] Fallen tree branch",
        "category": "Other",
        "location": "Basavanagudi, Bengaluru",
        "description": "A fallen tree branch has been reported near a public footpath. The exact ownership and responsibility need verification.",
        "outcome": "pending",
    },
    {
        "title": "[CT-DEMO-15] Suspected unsafe public area",
        "category": "Women's Safety",
        "location": "Koramangala, Bengaluru",
        "description": "A public area has been reported as poorly maintained and potentially unsafe due to inadequate lighting. An initial review is required.",
        "outcome": "pending",
    },
]


def create_backup():
    backup_dir = ROOT / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_path = backup_dir / f"civictrack-before-demo-{timestamp}.db"

    source = sqlite3.connect(str(DATABASE_PATH))
    destination = sqlite3.connect(str(backup_path))

    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()

    return backup_path


def check_duplicates():
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT title FROM complaints"
        ).fetchall()

    existing = {row["title"] for row in rows}

    duplicates = [
        item["title"]
        for item in COMPLAINTS
        if item["title"] in existing
    ]

    if duplicates:
        print("Demo records already exist. Refusing to create duplicates.")
        for title in duplicates:
            print(f"  - {title}")
        raise SystemExit(1)


def seed():
    initialize_database()
    check_duplicates()

    print("\nCreating database backup...")
    backup = create_backup()
    print(f"Backup: {backup}")

    created = []

    print("\nSubmitting 15 demo complaints...\n")

    for item in COMPLAINTS:
        complaint = submit_complaint({
            "title": item["title"],
            "category": item["category"],
            "location": item["location"],
            "description": item["description"],
        })

        created.append((complaint, item))
        print(f"  CREATED {complaint['reference']} | {item['title']}")

    print("\nProcessing employee workflow...\n")

    for complaint, item in created:
        complaint_id = complaint["id"]
        outcome = item["outcome"]

        if outcome == "pending":
            print(f"  PENDING  {complaint['reference']}")
            continue

        if outcome == "rejected":
            result = employee_action(
                complaint_id,
                "reject",
                EMPLOYEE,
                DEPARTMENT,
                item["reason"],
            )
            print(f"  REJECTED {result['reference']}")
            continue

        result = employee_action(
            complaint_id,
            "approve",
            EMPLOYEE,
            DEPARTMENT,
        )

        if outcome == "approved":
            print(f"  APPROVED {result['reference']}")
            continue

        result = employee_action(
            complaint_id,
            "take",
            EMPLOYEE,
            DEPARTMENT,
        )

        result = employee_action(
            complaint_id,
            "update",
            EMPLOYEE,
            DEPARTMENT,
            item["progress"],
        )

        if outcome == "in_progress":
            print(f"  IN PROGRESS {result['reference']}")
            continue

        result = employee_action(
            complaint_id,
            "resolve",
            EMPLOYEE,
            DEPARTMENT,
            item["resolution"],
        )

        print(f"  RESOLVED {result['reference']}")

    print("\n===== FINAL DATABASE SUMMARY =====")

    with get_connection() as connection:
        rows = connection.execute("""
            SELECT review_status, status, COUNT(*) AS total
            FROM complaints
            GROUP BY review_status, status
            ORDER BY review_status, status
        """).fetchall()

        total = connection.execute(
            "SELECT COUNT(*) FROM complaints"
        ).fetchone()[0]

        history = connection.execute(
            "SELECT COUNT(*) FROM complaint_updates"
        ).fetchone()[0]

    for row in rows:
        print(
            f"{row['review_status']:16} "
            f"{row['status']:14} "
            f"{row['total']}"
        )

    print(f"\nTotal complaints in database: {total}")
    print(f"Total history entries: {history}")
    print(f"New demo complaints created: {len(created)}")
    print("\nCivicTrack demo data seeding complete.")


if __name__ == "__main__":
    seed()
