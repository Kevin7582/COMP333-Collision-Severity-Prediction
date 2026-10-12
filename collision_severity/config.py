"""Data source locations and the phase-one experiment defaults."""

from pathlib import Path

COLLISIONS_URL = "https://data.cityofnewyork.us/resource/h9gi-nx95.csv"
COLLISION_START = "2001-01-01T00:00:00"
COLLISION_END = "2024-12-31T23:59:59"
COLLISION_LIMIT = 50_000

CENTRAL_PARK_WEATHER_URL = (
    "https://noaa-global-hourly-pds.s3.amazonaws.com/2024/72505394728.csv"
)
STATIONS_URL = (
    "https://www.ncei.noaa.gov/oa/"
    "global-historical-climatology-network/hourly/doc/ghcnh-station-list.csv"
)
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
NYC_BOUNDING_BOX = "-74.30,40.45,-73.65,40.95"
ROADWAY_FIELDS = (
    "OBJECTID,SEGMENT_NAME,POSTED_SPEED_LIMIT,NUM_LANES,AADT,FUNC_CLASS,ONEWAY"
)
