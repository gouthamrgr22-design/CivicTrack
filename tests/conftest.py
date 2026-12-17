import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# The test suite must never make real geocoding requests. Individual
# geocoding tests opt in and inject a fake fetcher instead.
os.environ.setdefault("CIVICTRACK_GEOCODING_ENABLED", "0")
