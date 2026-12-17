"""Node harness for the Leaflet complaint display map (v4-map.js)."""

import shutil
import subprocess
import unittest

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class MapFrontendTests(unittest.TestCase):

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_display_map_grouping_popups_and_fit_bounds(self):
        result = subprocess.run(
            ["node", str(ROOT / "tests/map_display_harness.js")],
            capture_output=True,
            text=True,
            timeout=60,
        )

        self.assertEqual(
            result.returncode,
            0,
            result.stdout + result.stderr,
        )
        self.assertIn("ALL PASS", result.stdout)

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_complaint_list_filters(self):
        result = subprocess.run(
            ["node", str(ROOT / "tests/complaint_filters_harness.js")],
            capture_output=True,
            text=True,
            timeout=60,
        )

        self.assertEqual(
            result.returncode,
            0,
            result.stdout + result.stderr,
        )
        self.assertIn("ALL PASS", result.stdout)


if __name__ == "__main__":
    unittest.main()
