"""Download NYC collision records using the existing paginated query."""

from io import StringIO

import pandas as pd
import requests

from collision_severity import config


def download_collisions(
    start_date=config.COLLISION_START,
    end_date=config.COLLISION_END,
    max_rows=config.COLLISION_LIMIT,
    *,
    session=None,
):
    """Return up to max_rows collisions, ordered by collision ID.

    Date endpoints are inclusive. Requests never exceed 50,000 rows.
    A requests-compatible session can be supplied for testing or reuse.
    """
    if max_rows < 0:
        raise ValueError("max_rows must be nonnegative")
    client = session if session is not None else requests
    where = f"crash_date between '{start_date}' and '{end_date}'"
    response = client.get(
        config.COLLISIONS_URL.replace(".csv", ".json"),
        params={"$select": "count(*) as total", "$where": where},
        timeout=60,
    )
    response.raise_for_status()
    available = int(response.json()[0]["total"])
    print(f"Available collisions: {available:,}")

    frames = []
    target = min(max_rows, available)
    for offset in range(0, target, 50_000):
        response = client.get(
            config.COLLISIONS_URL,
            params={
                "$limit": min(50_000, target - offset),
                "$offset": offset,
                "$where": where,
                "$order": "collision_id",
            },
            timeout=120,
        )
        response.raise_for_status()
        frames.append(pd.read_csv(StringIO(response.text), low_memory=False))
        print(f"Downloaded {sum(len(frame) for frame in frames):,} rows")
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
