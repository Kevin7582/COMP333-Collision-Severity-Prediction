"""Selected working schema from COMP333_2025_Updated_Column_Selection.docx."""

from dataclasses import dataclass
from numbers import Integral, Real
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from pyproj import CRS

CRASH_COLUMNS = (
    "crash_id", "crash_date", "crash_time", "latitude", "longitude",
    "on_street_name", "cross_street_name", "off_street_name", "borough", "zip_code",
    "vehicle_type_code1", "vehicle_type_code2", "number_of_persons_injured",
    "number_of_persons_killed", "contributing_factor_vehicle_1",
    "contributing_factor_vehicle_2",
)
ROAD_COLUMNS = (
    "OBJECTID", "geometry", "Roadway_Name", "County_Name", "ROUTE_ID",
    "FROM_MEASURE", "TO_MEASURE", "Roadway_Type", "Functional_Class_Desc",
    "Posted_Speed_Limit_MPH", "AADT_Current_Estimate", "One_Way",
    "AADT_Last_Actual_Count_Year",
)
WEATHER_VALUES = (
    "temperature", "visibility", "wind_speed", "wind_direction",
    "relative_humidity", "precipitation",
)
WEATHER_QC = tuple(f"{c}_Quality_Code" for c in WEATHER_VALUES)
WEATHER_COLUMNS = (
    "STATION", "station_id", "DATE", "LATITUDE", "LONGITUDE",
    *WEATHER_VALUES, *WEATHER_QC, "precipitation_Measurement_Code",
)
NYC_COUNTIES = ("Bronx", "Kings", "New York", "Queens", "Richmond")
# Deliberate allowlist: outcomes, IDs, match evidence and conditional fields never
# enter model inputs implicitly. Vehicle types assume prediction at crash reporting.
MODEL_FEATURES = (
    "crash_hour", "crash_weekday", "crash_month", "borough",
    "vehicle_type_code1", "vehicle_type_code2", "weather_temperature",
    "weather_visibility", "weather_wind_speed", "weather_relative_humidity",
    "road_Roadway_Type", "road_Functional_Class_Desc",
)


@dataclass(frozen=True)
class IntegrationConfig:
    projected_crs: str = "EPSG:32618"  # WGS84 / UTM zone 18N, metres
    bounds: tuple[float, float, float, float] = (-74.30, 40.45, -73.65, 40.95)
    road_radius_m: float = 50.0
    road_name_weight: float = 0.65
    road_min_name_similarity: float = 0.80
    road_min_score: float = 0.70
    road_min_score_margin: float = 0.08
    road_nameless_max_distance_m: float = 10.0
    road_nameless_min_gap_m: float = 10.0
    weather_tolerance_minutes: float = 90.0
    weather_max_station_distance_km: float = 30.0
    sample_size: int = 2000
    random_seed: int = 333

    def __post_init__(self):
        crs = CRS(self.projected_crs)
        if not crs.is_projected or any(a.unit_conversion_factor != 1 for a in crs.axis_info):
            raise ValueError("projected_crs must be a projected CRS measured in metres")
        for key in ("road_radius_m", "weather_tolerance_minutes", "weather_max_station_distance_km"):
            if not np.isfinite(getattr(self, key)) or getattr(self, key) <= 0:
                raise ValueError(f"{key} must be finite and positive")
        for key in ("road_name_weight", "road_min_name_similarity", "road_min_score", "road_min_score_margin"):
            if not 0 <= getattr(self, key) <= 1:
                raise ValueError(f"{key} must be between 0 and 1")
        if not 0 <= self.road_nameless_max_distance_m <= self.road_radius_m:
            raise ValueError("nameless distance must be within road radius")
        if not np.isfinite(self.road_nameless_min_gap_m) or self.road_nameless_min_gap_m < 0:
            raise ValueError("nameless gap must be finite and nonnegative")
        if self.sample_size < 1:
            raise ValueError("sample_size must be positive")
        west, south, east, north = self.bounds
        if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
            raise ValueError("invalid coordinate bounds")


def require_columns(frame, columns, label):
    missing = sorted(set(columns) - set(frame.columns))
    if missing:
        raise ValueError(f"{label}: missing required fields: {', '.join(missing)}")


def read_selected(path, columns, *, geometry=False):
    """Validate physical types before a column-projected Parquet read.

    All selected columns must exist; null-typed optional measurements are valid.
    Text-coded weather measurements intentionally permit text or numeric types.
    """
    path = Path(path)
    schema = pq.read_schema(path)
    missing = sorted(set(columns) - set(schema.names))
    if missing:
        raise ValueError(f"{path}: missing required fields: {', '.join(missing)}")
    numeric = {
        "latitude", "longitude", "zip_code", "number_of_persons_injured",
        "number_of_persons_killed", "OBJECTID", "FROM_MEASURE", "TO_MEASURE",
        "Posted_Speed_Limit_MPH", "AADT_Current_Estimate", "AADT_Last_Actual_Count_Year",
        "LATITUDE", "LONGITUDE", "temperature", "wind_speed", "precipitation",
    }
    for name in columns:
        dtype = schema.field(name).type
        if pa.types.is_null(dtype):
            continue
        is_number = pa.types.is_integer(dtype) or pa.types.is_floating(dtype)
        is_text = pa.types.is_string(dtype) or pa.types.is_large_string(dtype)
        valid = is_number if name in numeric else is_text
        if name == "crash_id":
            valid = is_text or is_number
        if name in WEATHER_VALUES or name.endswith("_Quality_Code"):
            valid = is_number or is_text
        if name in ("DATE", "crash_date"):
            valid = is_text or pa.types.is_timestamp(dtype) or pa.types.is_date(dtype)
        if name == "geometry":
            valid = pa.types.is_binary(dtype) or pa.types.is_large_binary(dtype)
        if not valid:
            raise ValueError(f"{path}: unsupported type {dtype} for {name}")
    reader = gpd.read_parquet if geometry else pd.read_parquet
    return reader(path, columns=list(columns))


def normalize_crash_ids(values):
    """Preserve text IDs and read legacy numeric caches without losing precision."""
    def as_text(value):
        if pd.isna(value):
            raise ValueError("Crash IDs must be nonnull and nonblank")
        if isinstance(value, str):
            if not value.strip():
                raise ValueError("Crash IDs must be nonnull and nonblank")
            return value
        if isinstance(value, Integral) and not isinstance(value, (bool, np.bool_)):
            return str(value)
        # Float caches can arise from missing numeric IDs. Reject values whose
        # integer identity may already have been lost to floating-point rounding.
        if (isinstance(value, Real) and not isinstance(value, (bool, np.bool_))
                and np.isfinite(value) and float(value).is_integer() and abs(value) < 2**53):
            return str(int(value))
        raise ValueError("Crash IDs must be text or exact integers; invalid legacy numeric ID")

    result = values.map(as_text).astype("string")
    if result.duplicated().any():
        raise ValueError("Crash IDs must be unique; resolve duplicate source records first")
    return result


def valid_coordinates(frame, config, *, lon="longitude", lat="latitude"):
    west, south, east, north = config.bounds
    return (
        pd.to_numeric(frame[lon], errors="coerce").between(west, east)
        & pd.to_numeric(frame[lat], errors="coerce").between(south, north)
    ).fillna(False)


def crash_points(crashes, config):
    """Return valid points with their original row indices; never silently drop rows."""
    valid = valid_coordinates(crashes, config)
    return gpd.GeoSeries(
        gpd.points_from_xy(crashes.loc[valid, "longitude"], crashes.loc[valid, "latitude"]),
        index=crashes.index[valid], crs="EPSG:4326",
    ).to_crs(config.projected_crs)
