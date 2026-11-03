"""Download NYC crash records using the existing paginated query."""

from io import StringIO
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd
import requests

from crashes_severity import config


def download_crashes(
    start_date=config.CRASHES_START,
    end_date=config.CRASHES_END,
    max_rows=config.CRASHES_LIMIT,
    *,
    session=None,
):
    """Return up to max_rows crashes, ordered by crash ID.

    Date endpoints are inclusive. Requests never exceed 50,000 rows.
    A requests-compatible session can be supplied for testing or reuse.
    """
    if max_rows < 0:
        raise ValueError("max_rows must be nonnegative")
    client = session if session is not None else requests
    where = f"crash_date between '{start_date}' and '{end_date}'"
    response = client.get(
        config.CRASHES_URL.replace(".csv", ".json"),
        params={"$select": "count(*) as total", "$where": where},
        timeout=60,
    )
    response.raise_for_status()
    available = int(response.json()[0]["total"])
    print(f"Available crashes: {available:,}")

    frames = []
    target = min(max_rows, available)
    for offset in range(0, target, 50_000):
        response = client.get(
            config.CRASHES_URL,
            params={
                "$limit": min(50_000, target - offset),
                "$offset": offset,
                "$where": where,
                "$order": "collision_id",  # Required field name in the source API.
            },
            timeout=120,
        )
        response.raise_for_status()
        chunk = pd.read_csv(StringIO(response.text), low_memory=False, dtype={"collision_id": "string"})
        frames.append(chunk.rename(columns={"collision_id": "crash_id"}))
        print(f"Downloaded {sum(len(frame) for frame in frames):,} rows")
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def cache_crashes(
    output_dir=config.CRASHES_OUTPUT_DIR,
    start_date=config.CRASHES_START,
    end_date=config.CRASHES_END,
    max_rows=config.CRASHES_LIMIT,
    *,
    refresh=False,
    session=None,
):
    """Download crashes once, then reuse their local Parquet file.

    Different URLs, dates, or row limits get separate cache files. Set refresh
    to True to download the same query again. The initial download uses Pandas;
    open_crashes_dataset provides lazy DuckDB access afterwards.
    """
    if max_rows < 0:
        raise ValueError("max_rows must be nonnegative")
    query = json.dumps([config.CRASHES_URL, start_date, end_date, max_rows])
    key = sha256(query.encode()).hexdigest()[:16]
    output_dir = Path(output_dir)
    output_file = output_dir / f"crashes_{key}.parquet"
    if output_file.exists() and not refresh:
        print(f"Using cached crashes: {output_file}")
        return output_file

    crashes = download_crashes(start_date, end_date, max_rows, session=session)
    if crashes.empty and len(crashes.columns) == 0:
        # DuckDB needs at least one column, even when there are no records.
        crashes = pd.DataFrame({"crash_id": pd.Series(dtype="string")})
    output_dir.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output_dir, suffix=".tmp", delete=False) as temp:
        temporary_file = Path(temp.name)
    try:
        crashes.to_parquet(temporary_file, index=False)
        temporary_file.replace(output_file)
    finally:
        temporary_file.unlink(missing_ok=True)
    print(f"Crashes saved: {output_file}")
    return output_file


def open_crashes_dataset(file, connection):
    """Read cached crashes lazily; keep the caller's DuckDB connection open."""
    return connection.read_parquet(str(file))
