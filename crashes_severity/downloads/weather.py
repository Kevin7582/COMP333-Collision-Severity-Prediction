"""Discover NYC weather stations and cache their date-filtered observations."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd
import geopandas as gpd
import requests
from shapely.geometry import Point

from crashes_severity import config
from crashes_severity.downloads.boroughs import cache_boroughs


@dataclass
class WeatherDownloadResult:
    """Keep download diagnostics separate from the observation dataset."""

    files: list[Path]
    errors: list[tuple[str, int, str]]


def find_borough(longitude, latitude, boroughs):
    """Return the borough covering a station, including boundary points."""
    point = Point(longitude, latitude)
    for polygon, name in boroughs:
        if polygon.covers(point):
            return name
    return None


def discover_nyc_stations(*, session=None, boroughs_output_dir=config.BOROUGHS_OUTPUT_DIR):
    """Find New York weather stations inside the five borough boundaries."""
    client = session if session is not None else requests
    response = client.get(config.STATIONS_URL, timeout=120)
    response.raise_for_status()
    stations = pd.read_csv(BytesIO(response.content), header=None, low_memory=False)
    stations = stations.iloc[:, :6].copy()
    stations.columns = [
        "station_id", "latitude", "longitude", "elevation", "state", "name"
    ]
    for column in ("latitude", "longitude"):
        stations[column] = pd.to_numeric(stations[column], errors="coerce")
    stations = stations.loc[
        stations["station_id"].astype(str).str.startswith("US")
        & stations["state"].eq("NY")
        & stations["latitude"].notna()
        & stations["longitude"].notna()
    ].copy()

    boundaries = gpd.read_parquet(cache_boroughs(boroughs_output_dir, session=client))
    boroughs = [
        (row.geometry, row.boroname)
        for row in boundaries.itertuples(index=False)
    ]
    stations["borough"] = [
        find_borough(row.longitude, row.latitude, boroughs)
        for row in stations.itertuples(index=False)
    ]
    return stations.dropna(subset=["borough"]).copy()


def weather_cache_path(station_id, year, start_date, end_date, output_dir=config.WEATHER_OUTPUT_DIR):
    """Identify the source and requested UTC coverage within one calendar year."""
    start = pd.to_datetime(start_date, utc=True)
    end = pd.to_datetime(end_date, utc=True)
    if start >= end:
        raise ValueError("start_date must precede end_date")
    start = max(start, pd.Timestamp(year=year, month=1, day=1, tz="UTC"))
    end = min(end, pd.Timestamp(year=year + 1, month=1, day=1, tz="UTC"))
    query = json.dumps([config.WEATHER_BASE_URL, start.isoformat(), end.isoformat()])
    key = sha256(query.encode()).hexdigest()[:16]
    return Path(output_dir) / f"GHCNh_{station_id}_{year}_{key}.parquet"


def cached_weather_files(output_dir=config.WEATHER_OUTPUT_DIR,
                         start_date=config.WEATHER_START, end_date=config.WEATHER_END):
    """Find only caches for the configured window; never mix legacy snapshots."""
    start, end = pd.to_datetime(start_date, utc=True), pd.to_datetime(end_date, utc=True)
    if start >= end:
        raise ValueError("start_date must precede end_date")
    files = []
    for year in range(start.year, (end - pd.Timedelta(nanoseconds=1)).year + 1):
        pattern = weather_cache_path("*", year, start, end, output_dir).name
        files.extend(sorted(Path(output_dir).glob(pattern)))
    return files


def download_station_weather(
    stations,
    output_dir=config.WEATHER_OUTPUT_DIR,
    start_date=config.WEATHER_START,
    end_date=config.WEATHER_END,
    *,
    session=None,
):
    """Cache station-year Parquet files for [start_date, end_date).

    Cache filenames include source and per-year UTC window hashes. Matching
    files are reused; legacy unkeyed caches are preserved but not trusted.
    Missing station-years (404) are skipped; other failures are returned to the
    caller so a notebook can report them and retry on its next run.
    """
    start = pd.Timestamp(start_date)
    end = pd.Timestamp(end_date)
    start = start.tz_localize("UTC") if start.tzinfo is None else start.tz_convert("UTC")
    end = end.tz_localize("UTC") if end.tzinfo is None else end.tz_convert("UTC")
    if start >= end:
        raise ValueError("start_date must precede end_date")
    client = session if session is not None else requests
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    files, errors = [], []
    last_year = (end - pd.Timedelta(nanoseconds=1)).year
    for station in stations.itertuples(index=False):
        for year in range(start.year, last_year + 1):
            filename = f"GHCNh_{station.station_id}_{year}.parquet"
            output_file = weather_cache_path(station.station_id, year, start, end, output_dir)
            if output_file.exists():
                files.append(output_file)
                continue
            url = f"{config.WEATHER_BASE_URL}/{year}/parquet/{filename}"
            try:
                response = client.get(url, timeout=120)
                if response.status_code == 404:
                    continue
                response.raise_for_status()
                chunk = pd.read_parquet(BytesIO(response.content))
                dates = pd.to_datetime(chunk["DATE"], errors="coerce", utc=True)
                chunk = chunk.loc[(dates >= start) & (dates < end)].copy()
                if chunk.empty:
                    continue
                chunk["station_id"] = station.station_id
                chunk["station_name"] = station.name
                chunk["borough"] = station.borough
                with NamedTemporaryFile(dir=output_dir, suffix=".tmp", delete=False) as temp:
                    temporary = Path(temp.name)
                try:
                    chunk.to_parquet(temporary, index=False)
                    temporary.replace(output_file)
                finally:
                    temporary.unlink(missing_ok=True)
                files.append(output_file)
                print(f"{year} | {station.name} | {len(chunk):,} observations")
            except Exception as error:
                errors.append((station.station_id, year, str(error)))
                print(f"ERROR: {station.station_id}, {year}: {error}")
    return WeatherDownloadResult(files, errors)


def open_weather_dataset(files, connection):
    """Read cached files lazily using a caller-owned DuckDB connection.

    Keep the connection open while inspecting the returned relation.
    """
    if not files:
        raise ValueError("No weather files are available")
    return connection.read_parquet([str(path) for path in files], union_by_name=True)
