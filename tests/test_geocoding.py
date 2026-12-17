import os
import sqlite3
import tempfile
import unittest

from pathlib import Path
from unittest import mock

import core.database as database

from models.complaint import get_all_complaints
from services import geocoding_service
from services.complaint_service import submit_complaint


BASE_COMPLAINT = {
    "title": "Water not supplied",
    "category": "Water Leakage",
    "location": "Gotagi, Kushtagi taluk, Karnataka, India",
    "description": "No water for two days.",
}


def village_result():
    return {
        "lat": "15.9257479",
        "lon": "76.2044674",
        "addresstype": "village",
        "type": "village",
        "category": "place",
        "place_rank": 19,
        "display_name": "Gotagi, Kushtagi taluk, Koppal, Karnataka, India",
        "address": {
            "village": "Gotagi",
            "county": "Kushtagi taluk",
            "state": "Karnataka",
            "country": "India",
        },
    }


class GeocodingTests(unittest.TestCase):

    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.original_database_path = database.DATABASE_PATH
        database.DATABASE_PATH = (
            Path(self.temp_directory.name) / "test-civictrack.db"
        )
        database.initialize_database()

    def tearDown(self):
        database.DATABASE_PATH = self.original_database_path
        self.temp_directory.cleanup()

    # --------------------------------------------------
    # Schema
    # --------------------------------------------------

    def test_migration_adds_coordinate_columns_and_cache(self):
        with database.get_connection() as connection:
            columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(complaints)"
                )
            }
            tables = {
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }

        self.assertTrue({
            "latitude", "longitude", "location_accuracy",
            "location_source", "geocoded_at",
        }.issubset(columns))
        self.assertIn("geocode_cache", tables)

    # --------------------------------------------------
    # Coordinate parsing / validation
    # --------------------------------------------------

    def test_stored_coordinate_text_needs_no_provider(self):
        def fetcher(*args, **kwargs):
            raise AssertionError("provider must not be called")

        resolved = geocoding_service.geocode_location(
            "Coordinates: 22.276897, 75.95958",
            fetcher=fetcher,
        )

        self.assertEqual(resolved["latitude"], 22.276897)
        self.assertEqual(resolved["longitude"], 75.95958)
        self.assertEqual(resolved["accuracy"], "coordinates")

    def test_invalid_coordinates_are_rejected(self):
        for latitude, longitude in (
            (None, None),
            ("", ""),
            ("abc", "1"),
            (91, 10),
            (10, 181),
            (0, 0),
            (float("nan"), 10),
        ):
            self.assertIsNone(
                geocoding_service.valid_coordinates(latitude, longitude)
            )

    # --------------------------------------------------
    # Geocoding accuracy
    # --------------------------------------------------

    def test_village_result_is_mapped_and_cached(self):
        calls = []

        def fetcher(location, timeout=None):
            calls.append(location)
            return village_result()

        first = geocoding_service.geocode_location(
            BASE_COMPLAINT["location"], fetcher=fetcher
        )
        second = geocoding_service.geocode_location(
            BASE_COMPLAINT["location"], fetcher=fetcher
        )

        self.assertEqual(len(calls), 1)
        self.assertEqual(first["accuracy"], "village")
        self.assertEqual(second["accuracy"], "village")
        self.assertAlmostEqual(second["latitude"], 15.9257479)

    def test_district_result_is_labelled_district_not_village(self):
        result = {
            "lat": "15.7",
            "lon": "76.2",
            "addresstype": "county",
            "type": "county",
            "category": "boundary",
            "place_rank": 12,
            "display_name": "Kushtagi taluk, Koppal, Karnataka, India",
            "address": {"county": "Kushtagi taluk", "state": "Karnataka"},
        }

        resolved = geocoding_service.geocode_location(
            "Kushtagi taluk, Karnataka, India",
            fetcher=lambda *a, **k: result,
        )

        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["accuracy"], "district")
        self.assertNotEqual(resolved["accuracy"], "village")
        self.assertTrue(
            geocoding_service.is_approximate(resolved["accuracy"])
        )

    def test_state_level_result_is_rejected_as_too_coarse(self):
        result = {
            "lat": "15.3",
            "lon": "75.7",
            "addresstype": "state",
            "type": "state",
            "category": "boundary",
            "place_rank": 8,
            "display_name": "Karnataka, India",
        }

        resolved = geocoding_service.geocode_location(
            "Karnataka, India",
            fetcher=lambda *a, **k: result,
        )

        self.assertIsNone(resolved)

    def test_unrelated_result_is_rejected(self):
        result = {
            "lat": "10.0",
            "lon": "20.0",
            "addresstype": "city",
            "type": "city",
            "place_rank": 16,
            "display_name": "Somewhere Else, Another State, India",
        }

        resolved = geocoding_service.geocode_location(
            BASE_COMPLAINT["location"],
            fetcher=lambda *a, **k: result,
        )

        self.assertIsNone(resolved)

    def test_placeholder_location_is_never_sent(self):
        def fetcher(*args, **kwargs):
            raise AssertionError("provider must not be called")

        for location in (
            "Test Location",
            "Demo Location, Bengaluru",
            "Main Street",
        ):
            self.assertIsNone(
                geocoding_service.geocode_location(
                    location, fetcher=fetcher
                ),
                location,
            )

    def test_settlement_query_is_capped_at_locality(self):
        result = {
            "lat": "12.99",
            "lon": "77.75",
            "addresstype": "road",
            "type": "residential",
            "category": "highway",
            "place_rank": 26,
            "display_name": "Whitefield Main Road, Whitefield, Bengaluru",
            "address": {"suburb": "Whitefield", "city": "Bengaluru"},
        }

        resolved = geocoding_service.geocode_location(
            "Whitefield, Bengaluru",
            fetcher=lambda *a, **k: result,
        )

        self.assertEqual(resolved["accuracy"], "locality")

    def test_address_query_keeps_street_accuracy(self):
        result = {
            "lat": "12.85",
            "lon": "77.66",
            "addresstype": "road",
            "type": "residential",
            "category": "highway",
            "place_rank": 26,
            "display_name": "Hewlett Packard Avenue, Electronics City",
            "address": {"suburb": "Electronics City"},
        }

        resolved = geocoding_service.geocode_location(
            "Hewlett Packard Avenue, Electronics City, Karnataka, India",
            fetcher=lambda *a, **k: result,
        )

        self.assertEqual(resolved["accuracy"], "street")

    def test_simplified_fallback_query_keeps_settlement_level(self):
        calls = []

        def fetcher(location, timeout=None):
            calls.append(location)
            if len(calls) == 1:
                return None
            return {
                "lat": "22.37",
                "lon": "77.23",
                "addresstype": "railway",
                "type": "station",
                "category": "railway",
                "place_rank": 30,
                "display_name": "Timarni, Madhya Pradesh, India",
                "address": {"town": "Timarni", "state": "Madhya Pradesh"},
            }

        resolved = geocoding_service.geocode_location(
            "Timarni, Bahala, Madhya Pradesh, India",
            fetcher=fetcher,
        )

        self.assertEqual(
            calls,
            [
                "Timarni, Bahala, Madhya Pradesh, India",
                "Timarni, Madhya Pradesh, India",
            ],
        )
        self.assertEqual(resolved["accuracy"], "town")

    def test_unresolved_lookup_is_negatively_cached(self):
        calls = []

        def fetcher(location, timeout=None):
            calls.append(location)
            return None

        self.assertIsNone(
            geocoding_service.geocode_location(
                "Unfindable Place Name", fetcher=fetcher
            )
        )
        self.assertIsNone(
            geocoding_service.geocode_location(
                "Unfindable Place Name", fetcher=fetcher
            )
        )

        self.assertEqual(len(calls), 1)

    def test_provider_failure_returns_none_without_raising(self):
        def broken(location, timeout=None):
            raise OSError("network down")

        self.assertIsNone(
            geocoding_service.geocode_location(
                "Gotagi, Karnataka, India", fetcher=broken
            )
        )

    # --------------------------------------------------
    # Complaint submission
    # --------------------------------------------------

    def test_submit_complaint_stores_map_coordinates(self):
        complaint = submit_complaint({
            **BASE_COMPLAINT,
            "latitude": 15.9257,
            "longitude": 76.2044,
        })

        self.assertEqual(complaint["latitude"], 15.9257)
        self.assertEqual(complaint["longitude"], 76.2044)
        self.assertEqual(complaint["location_accuracy"], "coordinates")
        self.assertEqual(complaint["location_source"], "map-picker")
        # Original location text is preserved.
        self.assertEqual(complaint["location"], BASE_COMPLAINT["location"])

    def test_submit_complaint_rejects_invalid_map_coordinates(self):
        with self.assertRaises(ValueError):
            submit_complaint({
                **BASE_COMPLAINT,
                "latitude": 999,
                "longitude": 76.2,
            })

    def test_submit_complaint_survives_geocoding_failure(self):
        with mock.patch.dict(
            os.environ, {"CIVICTRACK_GEOCODING_ENABLED": "1"}
        ), mock.patch.object(
            geocoding_service,
            "geocode_location",
            return_value=None,
        ):
            complaint = submit_complaint(BASE_COMPLAINT)

        self.assertIsNone(complaint["latitude"])
        self.assertIsNone(complaint["longitude"])
        self.assertEqual(complaint["reference"].startswith("CT-"), True)

    def test_submit_complaint_survives_unexpected_geocoder_error(self):
        with mock.patch.dict(
            os.environ, {"CIVICTRACK_GEOCODING_ENABLED": "1"}
        ), mock.patch.object(
            geocoding_service,
            "geocode_location",
            side_effect=RuntimeError("unexpected"),
        ):
            complaint = submit_complaint(BASE_COMPLAINT)

        self.assertIsNone(complaint["latitude"])
        self.assertEqual(complaint["location"], BASE_COMPLAINT["location"])

    def test_submit_complaint_resolves_location_once(self):
        captured = []

        def fake_geocode(location, **kwargs):
            captured.append(location)
            return {
                "latitude": 15.9257,
                "longitude": 76.2044,
                "accuracy": "village",
                "display_name": "Gotagi, Karnataka, India",
                "source": "nominatim",
            }

        with mock.patch.dict(
            os.environ, {"CIVICTRACK_GEOCODING_ENABLED": "1"}
        ), mock.patch.object(
            geocoding_service,
            "geocode_location",
            side_effect=fake_geocode,
        ):
            complaint = submit_complaint(BASE_COMPLAINT)

        self.assertEqual(captured, [BASE_COMPLAINT["location"]])
        self.assertEqual(complaint["latitude"], 15.9257)
        self.assertEqual(complaint["location_accuracy"], "village")
        self.assertEqual(complaint["location_source"], "nominatim")

    def test_only_location_text_is_sent_to_provider(self):
        sent = []

        def fetcher(location, timeout=None):
            sent.append(location)
            return village_result()

        with mock.patch.dict(
            os.environ, {"CIVICTRACK_GEOCODING_ENABLED": "1"}
        ), mock.patch.object(
            geocoding_service, "fetch_nominatim", side_effect=fetcher
        ):
            submit_complaint({
                **BASE_COMPLAINT,
                "title": "Private title",
                "description": "Citizen name and phone 9999999999",
            })

        self.assertEqual(sent, [BASE_COMPLAINT["location"]])
        self.assertNotIn("9999999999", sent[0])
        self.assertNotIn("Private title", sent[0])

    def test_public_listing_includes_coordinates_but_not_user_id(self):
        submit_complaint({
            **BASE_COMPLAINT,
            "latitude": 15.9257,
            "longitude": 76.2044,
        })

        complaints = get_all_complaints()

        self.assertEqual(len(complaints), 1)
        self.assertEqual(complaints[0]["latitude"], 15.9257)
        self.assertNotIn("user_id", complaints[0])


if __name__ == "__main__":
    unittest.main()
