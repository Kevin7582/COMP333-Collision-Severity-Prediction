"""Missing-value handling for the integrated 2025 crash dataset (Phase 1, part D).

Each rule below is based on checks run on the integrated data:

* (0, 0) crash coordinates are placeholders for an unknown location, so they
  become NaN and are flagged in ``location_was_zero``.
* A missing ``borough`` is filled from the crash coordinates when the point lies
  inside a borough boundary; otherwise it becomes ``"UNKNOWN"``. A ZIP fallback
  was tested and rejected: no crash had a ZIP code without usable coordinates.
* A missing ``vehicle_type_code2`` means "no second vehicle" only when the
  second contributing factor is also missing. When that factor is present, a
  second party probably existed, so the value becomes ``"UNKNOWN"``.
* Missing road categories come from crashes that were not matched to a road,
  so they become ``"UNMATCHED"``.
* Weather measurements are NOT filled. Filling them with dataset-wide averages
  would leak information from future test data into training, so imputation is
  left to the modelling phase. Each one gets a 0/1 ``*_missing`` flag instead.

All other columns are left unchanged. No rows are added or removed.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import shapely
from shapely.geometry import shape

from crashes_severity import config
from crashes_severity.integration.schema import IntegrationConfig, require_columns, valid_coordinates

INTEGRATED_FILE = Path("data/integrated/collisions_2025.parquet")
PREPARED_FILE = Path("data/prepared/collisions_2025_missing_handled.parquet")

UNKNOWN = "UNKNOWN"
NO_SECOND_VEHICLE = "NO_SECOND_VEHICLE"
UNMATCHED = "UNMATCHED"

ROAD_CATEGORIES = ("road_Roadway_Type", "road_Functional_Class_Desc")
WEATHER_FEATURES = (
    "weather_temperature", "weather_visibility",
    "weather_wind_speed", "weather_relative_humidity",
)
REQUIRED_COLUMNS = (
    "latitude", "longitude", "borough", "vehicle_type_code1", "vehicle_type_code2",
    "contributing_factor_vehicle_2", "road_match_status", *ROAD_CATEGORIES, *WEATHER_FEATURES,
)


@dataclass
class MissingValueResult:
    """The prepared data plus the evidence needed for the Phase 1 report."""

    data: pd.DataFrame
    summary: pd.DataFrame  # missing values per treated column, before and after
    rules: pd.DataFrame    # how many rows each rule changed
    vehicle2_evidence: pd.DataFrame  # crosstab behind the vehicle_type_code2 rule


def fetch_borough_boundaries(*, session=None):
    """Download the five NYC borough polygons as (polygon, UPPERCASE name) pairs.

    Crash records spell boroughs in capitals (e.g. "STATEN ISLAND"), while the
    boundary file uses "Staten Island", so names are converted to upper case.
    """
    client = session if session is not None else requests
    response = client.get(config.BOROUGHS_URL, params={"$limit": 5}, timeout=120)
    response.raise_for_status()
    return [
        (shape(feature["geometry"]), feature["properties"]["boroname"].upper())
        for feature in response.json()["features"]
    ]


def _blank_to_missing(values):
    """Treat empty or whitespace-only text as missing, like a real null."""
    text = values.astype("string").str.strip()
    return values.mask(text.eq("").fillna(False))


def _boroughs_from_points(longitude, latitude, boroughs):
    """Return the borough containing each point, or missing if none does."""
    points = shapely.points(longitude.to_numpy(dtype=float), latitude.to_numpy(dtype=float))
    found = pd.Series(pd.NA, index=longitude.index, dtype="string")
    for polygon, name in boroughs:
        # covers() also accepts points exactly on a boundary line.
        inside = shapely.covers(polygon, points) & found.isna().to_numpy()
        found[inside] = name
    return found


def handle_missing(crashes, boroughs, *, integration_config=IntegrationConfig()):
    """Apply the Part D missing-value rules and report what changed.

    ``crashes`` is the integrated dataset (``data/integrated/collisions_2025.parquet``).
    ``boroughs`` is a list of (polygon, name) pairs, e.g. from
    ``fetch_borough_boundaries()``. The input DataFrame is not modified.
    """
    require_columns(crashes, REQUIRED_COLUMNS, "integrated crashes")
    df = crashes.copy()
    treated = ["latitude", "longitude", "borough", "vehicle_type_code1",
               "vehicle_type_code2", *ROAD_CATEGORIES, *WEATHER_FEATURES]
    before = df[treated].isna().sum()
    rules = []

    def record(column, rule, mask):
        rules.append({"column": column, "rule": rule, "rows": int(mask.sum())})

    # 1. Disguised missing locations: (0, 0) is a placeholder, not a crash site.
    zero = (df["latitude"].eq(0) & df["longitude"].eq(0)).fillna(False)
    df["location_was_zero"] = zero.astype("int8")
    df.loc[zero, ["latitude", "longitude"]] = np.nan
    record("latitude/longitude", "(0, 0) placeholder -> NaN", zero)

    # 2. Borough: keep recorded values, fill from coordinates, else UNKNOWN.
    df["borough"] = _blank_to_missing(df["borough"])
    missing = df["borough"].isna()
    df["borough_source"] = pd.Series("original", index=df.index, dtype="string")
    usable = missing & valid_coordinates(df, integration_config)
    looked_up = _boroughs_from_points(df.loc[usable, "longitude"], df.loc[usable, "latitude"], boroughs)
    filled = looked_up.dropna()
    df.loc[filled.index, "borough"] = filled
    df.loc[filled.index, "borough_source"] = "coordinates"
    still_missing = df["borough"].isna()
    df.loc[still_missing, "borough"] = UNKNOWN
    df.loc[still_missing, "borough_source"] = "unknown"
    record("borough", "filled from coordinates (point in borough boundary)", df["borough_source"].eq("coordinates"))
    record("borough", f"no usable location -> {UNKNOWN}", still_missing & ~usable)
    record("borough", f"coordinates outside every borough -> {UNKNOWN}", still_missing & usable)

    # 3. First vehicle type: not recorded, and no other column can supply it.
    df["vehicle_type_code1"] = _blank_to_missing(df["vehicle_type_code1"])
    missing = df["vehicle_type_code1"].isna()
    df.loc[missing, "vehicle_type_code1"] = UNKNOWN
    record("vehicle_type_code1", f"not recorded -> {UNKNOWN}", missing)

    # 4. Second vehicle type: use the second contributing factor to tell
    #    "no second vehicle" apart from "second vehicle type not recorded".
    df["vehicle_type_code2"] = _blank_to_missing(df["vehicle_type_code2"])
    missing = df["vehicle_type_code2"].isna()
    factor_missing = _blank_to_missing(df["contributing_factor_vehicle_2"]).isna()
    evidence = pd.crosstab(missing, factor_missing,
                           rownames=["vehicle 2 missing"], colnames=["factor 2 missing"])
    single = missing & factor_missing
    unclear = missing & ~factor_missing
    df.loc[single, "vehicle_type_code2"] = NO_SECOND_VEHICLE
    df.loc[unclear, "vehicle_type_code2"] = UNKNOWN
    record("vehicle_type_code2", f"factor 2 also missing -> {NO_SECOND_VEHICLE}", single)
    record("vehicle_type_code2", f"factor 2 present -> {UNKNOWN}", unclear)

    # 5. Road categories: missing because the crash was not matched to a road.
    road_matched = df["road_match_status"].astype("string").str.startswith("matched").fillna(False)
    for column in ROAD_CATEGORIES:
        df[column] = _blank_to_missing(df[column])
        missing = df[column].isna()
        df.loc[missing & ~road_matched, column] = UNMATCHED
        df.loc[missing & road_matched, column] = UNKNOWN
        record(column, f"no road match -> {UNMATCHED}", missing & ~road_matched)
        record(column, f"matched road without this attribute -> {UNKNOWN}", missing & road_matched)

    # 6. Weather measurements: flag, do not fill (imputation is fitted in Phase 2).
    for column in WEATHER_FEATURES:
        missing = df[column].isna()
        df[f"{column}_missing"] = missing.astype("int8")
        record(column, "left as NaN, flagged in *_missing", missing)

    after = df[treated].isna().sum()
    summary = pd.DataFrame({"missing_before": before, "missing_after": after})
    summary["percent_before"] = (summary["missing_before"] / len(df) * 100).round(2)
    summary["percent_after"] = (summary["missing_after"] / len(df) * 100).round(2)
    summary.index.name = "column"
    if len(df) != len(crashes):
        raise AssertionError("Missing-value handling must not add or remove rows")
    return MissingValueResult(df, summary, pd.DataFrame(rules), evidence)


def run_missing_value_step(input_file=INTEGRATED_FILE, output_file=PREPARED_FILE, *, boroughs=None):
    """Read the integrated dataset, handle missing values and save the result.

    This is the notebook's Step 4. ``boroughs`` is downloaded when not given;
    tests pass their own polygons so no network access is needed.
    """
    crashes = pd.read_parquet(input_file)
    result = handle_missing(crashes, boroughs if boroughs is not None else fetch_borough_boundaries())
    output_file = Path(output_file)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    result.data.to_parquet(output_file, index=False)
    return result
