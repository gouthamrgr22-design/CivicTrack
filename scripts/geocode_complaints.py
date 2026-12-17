#!/usr/bin/env python
"""Geocode existing CivicTrack complaints.

Resolves coordinates for complaints that only have location text, using
OpenStreetMap Nominatim (rate limited, cached). Complaints that already
store valid coordinates are left untouched unless --force is given.

Defaults to a dry run: nothing is written to the database unless
--apply is passed.

Examples:

    # Preview what would be resolved in an isolated database copy
    python scripts/geocode_complaints.py --database /tmp/civictrack-copy.db

    # Write coordinates (a backup is created first)
    python scripts/geocode_complaints.py --apply

Only the location text is sent to the geocoding provider.
"""

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"

sys.path.insert(0, str(APP))

import core.database as database  # noqa: E402

from services import geocoding_service  # noqa: E402


def parse_arguments():
    parser = argparse.ArgumentParser(
        description="Backfill complaint coordinates from location text."
    )
    parser.add_argument(
        "--database",
        default=str(database.DATABASE_PATH),
        help="SQLite database to read (default: data/civictrack.db)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write resolved coordinates (default: dry run)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-resolve complaints that already have coordinates",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Process at most N complaints (0 = all)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=geocoding_service.DEFAULT_TIMEOUT,
        help="Per-request network timeout in seconds",
    )
    parser.add_argument(
        "--no-geocode",
        action="store_true",
        help="Only import coordinates already stored in location text",
    )
    return parser.parse_args()


def main():
    args = parse_arguments()

    database_path = Path(args.database).expanduser().resolve()

    if not database_path.exists():
        print(f"Database not found: {database_path}")
        return 2

    database.DATABASE_PATH = database_path

    if args.apply:
        backup = database.backup_database("pre-geocoding")
        if backup is not None:
            print(f"Backup: {backup}")

    # Adds the coordinate columns and the geocode cache when missing.
    database.initialize_database()

    with database.get_connection() as connection:
        rows = connection.execute("""
            SELECT id, reference, location, latitude, longitude
            FROM complaints
            ORDER BY id
        """).fetchall()

    if args.limit and args.limit > 0:
        rows = rows[:args.limit]

    resolved_count = 0
    skipped_existing = 0
    unresolved = []

    print(f"Database: {database_path}")
    print(f"Mode: {'APPLY' if args.apply else 'DRY RUN'}")
    print()

    for row in rows:
        complaint_id = row["id"]
        reference = row["reference"]
        location = row["location"] or ""

        existing = geocoding_service.valid_coordinates(
            row["latitude"], row["longitude"]
        )

        if existing and not args.force:
            skipped_existing += 1
            continue

        resolved = geocoding_service.geocode_location(
            location,
            write_cache=args.apply,
            timeout=args.timeout,
            # In --no-geocode mode a fetcher that never finds anything
            # still imports "Coordinates: lat, lng" location text.
            fetcher=(
                (lambda *_, **__: None) if args.no_geocode else None
            ),
        )

        if not resolved:
            unresolved.append((reference, location))
            print(f"  [--] {reference}: could not resolve {location!r}")
            continue

        resolved_count += 1
        print(
            f"  [ok] {reference}: {location!r} -> "
            f"{resolved['latitude']:.6f}, {resolved['longitude']:.6f} "
            f"({resolved['accuracy']}, {resolved['source']})"
        )

        if args.apply:
            with database.get_connection() as connection:
                connection.execute("""
                    UPDATE complaints
                    SET latitude = ?,
                        longitude = ?,
                        location_accuracy = ?,
                        location_source = ?,
                        geocoded_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                """, (
                    resolved["latitude"],
                    resolved["longitude"],
                    resolved["accuracy"],
                    resolved["source"],
                    complaint_id,
                ))

    print()
    print("Summary")
    print(f"  Already mapped (skipped): {skipped_existing}")
    print(f"  Resolved:                 {resolved_count}")
    print(f"  Unresolved:               {len(unresolved)}")

    if unresolved:
        print()
        print("Unresolved locations (left unmapped on purpose):")
        for reference, location in unresolved:
            print(f"  - {reference}: {location!r}")

    if not args.apply:
        print()
        print("Dry run only. Re-run with --apply to store coordinates.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
