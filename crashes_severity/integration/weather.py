"""GHCN-hourly station/time integration; no daily joins or future observations."""

from hashlib import sha256

import numpy as np
import pandas as pd
from pyproj import Geod

from .schema import (
    IntegrationConfig,
    WEATHER_COLUMNS,
    WEATHER_VALUES,
    WEATHER_QC,
    WEATHER_MEASUREMENT_CODES,
    require_columns,
    valid_coordinates,
)

GEOD = Geod(ellps="WGS84")
CORE_WEATHER = ("temperature", "visibility", "wind_speed", "relative_humidity")


def crash_timestamps(crashes):
    """Localize NYC wall time without guessing either fold of an ambiguous hour."""
    require_columns(crashes, ["crash_date", "crash_time"], "crashes")
    text = crashes.crash_date.astype("string").str[:10] + " " + crashes.crash_time.astype("string").str.strip()
    local = pd.to_datetime(text, format="%Y-%m-%d %H:%M", errors="coerce")
    utc = local.dt.tz_localize("America/New_York", ambiguous="NaT", nonexistent="NaT").dt.tz_convert("UTC")
    ambiguous = local.notna() & local.dt.tz_localize(
        "America/New_York", ambiguous="NaT", nonexistent="shift_forward"
    ).isna()
    nonexistent = local.notna() & local.dt.tz_localize(
        "America/New_York", ambiguous=False, nonexistent="NaT"
    ).isna()
    status = pd.Series("valid", index=crashes.index)
    status.loc[local.isna()] = "invalid_timestamp"
    status.loc[ambiguous] = "ambiguous_dst"
    status.loc[nonexistent] = "nonexistent_dst"
    return pd.DataFrame({
        "crash_timestamp_local": local, "crash_timestamp_utc": utc,
        "crash_timestamp_status": status, "crash_hour": local.dt.hour.astype("Int64"),
        "crash_weekday": local.dt.dayofweek.astype("Int64"), "crash_month": local.dt.month.astype("Int64"),
    })


class WeatherMatcher:
    def __init__(self, weather, config=IntegrationConfig(), *, station_metadata=None):
        require_columns(weather, WEATHER_COLUMNS, "GHCN-hourly weather")
        self.config = config
        self.diagnostics = {"input_rows": len(weather)}
        weather = weather.copy()
        for col in ("STATION", "station_id"):
            weather[col] = weather[col].astype("string").str.strip().replace("", pd.NA)
        mismatch = weather.STATION.notna() & weather.station_id.notna() & weather.STATION.ne(weather.station_id)
        if mismatch.any():
            raise ValueError("GHCN-hourly STATION disagrees with downloader station_id")
        weather["station_id"] = weather.STATION.fillna(weather.station_id)
        weather["DATE"] = pd.to_datetime(weather.DATE, errors="coerce", utc=True, format="mixed")
        valid_keys = weather.station_id.notna() & weather.DATE.notna()
        self.diagnostics["invalid_station_or_timestamp_rows"] = int((~valid_keys).sum())
        weather = weather.loc[valid_keys].copy()
        for col in ("LATITUDE", "LONGITUDE"):
            weather[col] = pd.to_numeric(weather[col], errors="coerce")
        if station_metadata is not None:
            require_columns(station_metadata, ["station_id", "latitude", "longitude"], "station metadata")
            if station_metadata.station_id.isna().any() or station_metadata.station_id.duplicated().any():
                raise ValueError("Station metadata must have a unique nonnull station_id")
            metadata = station_metadata.set_index("station_id")
            for source, target in (("latitude", "LATITUDE"), ("longitude", "LONGITUDE")):
                weather[target] = weather[target].fillna(weather.station_id.map(metadata[source]))
        coordinate_ok = weather.LATITUDE.between(-90, 90) & weather.LONGITUDE.between(-180, 180)
        self.diagnostics["rows_without_station_coordinates"] = int((~coordinate_ok).sum())
        # Use supplied locations only. Never infer a station from its identifier.
        stations = []
        for station_id, group in weather.loc[coordinate_ok].groupby("station_id", sort=True):
            lat, lon = group.LATITUDE.median(), group.LONGITUDE.median()
            _, _, displacement = GEOD.inv(
                np.full(len(group), lon), np.full(len(group), lat),
                group.LONGITUDE.to_numpy(), group.LATITUDE.to_numpy(),
            )
            if np.max(displacement) > 100:
                raise ValueError(f"Station {station_id} changes location by >100 m; resolve its location history")
            stations.append({"station_id": station_id, "latitude": lat, "longitude": lon})
        self.stations = pd.DataFrame(stations, columns=["station_id", "latitude", "longitude"])
        self.diagnostics["stations_without_location"] = sorted(set(weather.station_id) - set(self.stations.station_id))
        self.diagnostics["numeric_values_made_missing"] = {}
        # Preserve source text for coded/string measurements and all selected QC.
        # QC is evidence, not a universal source-independent pass/fail flag.
        for col in WEATHER_VALUES:
            weather[f"{col}_raw"] = weather[col]
            numeric = pd.to_numeric(weather[col], errors="coerce").astype(float)
            numeric = numeric.where(np.isfinite(numeric))
            if col == "wind_direction":
                numeric = numeric.where(numeric.between(0, 360))  # e.g. 999 stays in *_raw
            elif col == "relative_humidity":
                numeric = numeric.where(numeric.between(0, 100))
            elif col in ("visibility", "wind_speed", "precipitation", "snow_depth"):
                numeric = numeric.where(numeric >= 0)
            self.diagnostics["numeric_values_made_missing"][col] = int((weather[col].notna() & numeric.isna()).sum())
            weather[col] = numeric
        weather["measurement_count"] = weather[list(CORE_WEATHER)].notna().sum(axis=1)
        keys = ["station_id", "DATE"]
        weather["duplicate_count"] = weather.groupby(keys).station_id.transform("size")
        fingerprint_columns = [
            *WEATHER_VALUES,
            *WEATHER_QC,
            *WEATHER_MEASUREMENT_CODES,
        ]
        weather["_fingerprint"] = ""
        duplicates = weather.duplicated(keys, keep=False)
        if duplicates.any():
            weather.loc[duplicates, "_fingerprint"] = weather.loc[duplicates, fingerprint_columns].astype("string").fillna("<NULL>").apply(
                lambda row: sha256(row.to_json().encode()).hexdigest(), axis=1
            )
        weather["duplicate_conflict"] = weather.groupby(keys)._fingerprint.transform("nunique").gt(1)
        # Prefer the record with most core measurements; stable content hash breaks
        # ties independently of file/read order. Do not synthesize a combined report.
        weather = weather.sort_values(keys + ["measurement_count", "_fingerprint"], ascending=[True, True, False, True])
        weather = weather.drop_duplicates(keys)
        self.diagnostics["duplicate_rows_removed"] = int(valid_keys.sum()) - len(weather)
        self.diagnostics["conflicting_duplicate_keys"] = int(weather.duplicate_conflict.sum())
        self.diagnostics["rows_without_core_measurements"] = int(weather.measurement_count.eq(0).sum())
        self.diagnostics["station_coverage"] = [
            {"station_id": station_id, "rows": len(group), "first_utc": str(group.DATE.min()),
             "last_utc": str(group.DATE.max())}
            for station_id, group in weather.groupby("station_id", sort=True)
        ]
        self.observations = weather.loc[weather.measurement_count.gt(0)].copy()

    def match(self, crashes):
        require_columns(crashes, ["latitude", "longitude", "crash_timestamp_utc"], "crashes")
        if not crashes.index.is_unique:
            raise ValueError("Crash row index must be unique")
        result = pd.DataFrame(index=crashes.index)
        result["weather_match_status"] = "invalid_coordinates"
        coord_ok = valid_coordinates(crashes, self.config)
        result.loc[coord_ok, "weather_match_status"] = "invalid_timestamp"
        usable = coord_ok & crashes.crash_timestamp_utc.notna()
        result.loc[usable, "weather_match_status"] = "no_station_within_radius"
        result["weather_station_id"] = pd.Series(index=result.index, dtype="string")
        result["weather_DATE_utc"] = pd.Series(index=result.index, dtype="datetime64[ns, UTC]")
        for col in ("weather_station_distance_km", "weather_time_difference_minutes", "weather_nearest_station_distance_km"):
            result[col] = np.nan
        result["weather_station_rank"] = pd.Series(index=result.index, dtype="Int64")
        result["weather_duplicate_count"] = pd.Series(index=result.index, dtype="Int64")
        result["weather_duplicate_conflict"] = pd.Series(index=result.index, dtype="boolean")
        result["weather_measurement_count"] = pd.Series(index=result.index, dtype="Int64")
        for col in WEATHER_VALUES:
            result[f"weather_{col}"] = np.nan
            result[f"weather_{col}_raw"] = pd.Series(index=result.index, dtype="string")
        for col in (*WEATHER_QC, *WEATHER_MEASUREMENT_CODES):
            result[f"weather_{col}"] = pd.Series(index=result.index, dtype="string")
        if not usable.any() or self.stations.empty:
            return result
        subset = crashes.loc[usable]
        distances = []
        for station in self.stations.itertuples(index=False):
            _, _, metres = GEOD.inv(subset.longitude.to_numpy(), subset.latitude.to_numpy(),
                                   np.full(len(subset), station.longitude), np.full(len(subset), station.latitude))
            distances.append(metres / 1000)
        distances = np.array(distances).T
        result.loc[subset.index, "weather_nearest_station_distance_km"] = distances.min(axis=1)
        # Stable station-ID tie breaking because self.stations is sorted by ID.
        ranks = np.argsort(np.argsort(distances, axis=1, kind="stable"), axis=1, kind="stable") + 1
        eligible = distances.min(axis=1) <= self.config.weather_max_station_distance_km
        result.loc[subset.index[eligible], "weather_match_status"] = "no_prior_observation_in_tolerance"
        chosen_distance = pd.Series(np.inf, index=subset.index)
        for station_index, station in enumerate(self.stations.itertuples(index=False)):
            nearby = distances[:, station_index] <= self.config.weather_max_station_distance_km
            if not nearby.any():
                continue
            observations = self.observations.loc[self.observations.station_id.eq(station.station_id)].sort_values("DATE")
            if observations.empty:
                continue
            left = subset.loc[nearby, ["crash_timestamp_utc"]].copy()
            left["_crash_index"] = left.index
            left["_distance"] = distances[nearby, station_index]
            left["_rank"] = ranks[nearby, station_index]
            matches = pd.merge_asof(
                left.sort_values("crash_timestamp_utc"), observations,
                left_on="crash_timestamp_utc", right_on="DATE", direction="backward",
                tolerance=pd.Timedelta(minutes=self.config.weather_tolerance_minutes),
            ).set_index("_crash_index")
            matches = matches.loc[matches.DATE.notna() & matches._distance.lt(chosen_distance.reindex(matches.index))]
            if matches.empty:
                continue
            idx = matches.index
            chosen_distance.loc[idx] = matches._distance
            result.loc[idx, "weather_match_status"] = "matched"
            result.loc[idx, "weather_station_id"] = station.station_id
            result.loc[idx, "weather_DATE_utc"] = matches.DATE
            result.loc[idx, "weather_station_distance_km"] = matches._distance
            result.loc[idx, "weather_station_rank"] = matches._rank.astype("Int64")
            result.loc[idx, "weather_time_difference_minutes"] = (matches.crash_timestamp_utc - matches.DATE).dt.total_seconds() / 60
            for col in (*WEATHER_VALUES, "duplicate_count", "duplicate_conflict", "measurement_count"):
                result.loc[idx, f"weather_{col}"] = matches[col]
            for col in (*WEATHER_QC, *WEATHER_MEASUREMENT_CODES, *(f"{c}_raw" for c in WEATHER_VALUES)):
                result.loc[idx, f"weather_{col}"] = matches[col].astype("string")
        return result
