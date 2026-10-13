"""Data source locations and the phase-one experiment defaults."""

from pathlib import Path

CRASHES_URL = "https://data.cityofnewyork.us/resource/h9gi-nx95.csv"
CRASHES_START = "2001-01-01T00:00:00"
CRASHES_END = "2024-12-31T23:59:59"
CRASHES_LIMIT = 50_000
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
WEATHER_BASE_URL = (
    "https://www.ncei.noaa.gov/oa/"
    "global-historical-climatology-network/hourly/access/by-year"
)
WEATHER_START = "2012-06-30"
WEATHER_END = "2026-06-11"  # Exclusive.
WEATHER_OUTPUT_DIR = Path("data/raw/nyc_weather")

ROADWAYS_URL = (
    "https://gisportaldev.dot.ny.gov/server/rest/services/"
    "Roadways/Roadways/MapServer/3/query"
)
ROADWAYS_OUTPUT_DIR = Path("data/raw/roadways")
NYC_BOUNDING_BOX = "-74.30,40.45,-73.65,40.95"
ROADWAY_FIELDS = (
    "OBJECTID,SEGMENT_NAME,POSTED_SPEED_LIMIT,NUM_LANES,AADT,FUNC_CLASS,ONEWAY"
)
