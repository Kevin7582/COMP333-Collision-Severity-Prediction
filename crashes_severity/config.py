"""Data source locations and the phase-one experiment defaults."""

from pathlib import Path

CRASHES_URL = "https://data.cityofnewyork.us/resource/h9gi-nx95.csv"
CRASHES_START = "2025-01-01T00:00:00"
CRASHES_END = "2025-12-31T23:59:59"
CRASHES_LIMIT = 1_000_000
CRASHES_OUTPUT_DIR = Path("data/raw/crashes")

STATIONS_URL = (
    "https://www.ncei.noaa.gov/oa/"
    "global-historical-climatology-network/hourly/doc/ghcnh-station-list.csv"
)
"""
 provides the geographic boundaries of NYC’s five boroughs: Manhattan, Brooklyn, Queens,
 the Bronx, and Staten Island.
"""
BOROUGHS_URL = "https://data.cityofnewyork.us/resource/gthc-hcne.geojson"
BOROUGHS_OUTPUT_DIR = Path("data/raw/boroughs")
WEATHER_BASE_URL = (
    "https://www.ncei.noaa.gov/oa/"
    "global-historical-climatology-network/hourly/access/by-year"
)
WEATHER_START = "2025-01-01"
WEATHER_END = "2026-01-02"  # Exclusive; includes the NYC year-end UTC buffer.
WEATHER_OUTPUT_DIR = Path("data/raw/nyc_weather")

ROADWAYS_URL = (
    "https://gis.dot.ny.gov/hostingny/rest/services/"
    "Roadways/RoadwayDataViewer/FeatureServer/6/query"
)
ROADWAYS_OUTPUT_DIR = Path("data/raw/roadways")
NYC_BOUNDING_BOX = "-74.30,40.45,-73.65,40.95"
# Preserve every source attribute from the requested layer 6 inventory.
ROADWAY_FIELDS = "*"
