"""Cache the borough boundary table used to locate NYC weather stations."""

from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

import geopandas as gpd
import requests

from crashes_severity import config


def cache_boroughs(output_dir=config.BOROUGHS_OUTPUT_DIR, *, session=None, refresh=False):
    """Save source properties and geometry as GeoParquet; reuse the local file."""
    key = sha256(config.BOROUGHS_URL.encode()).hexdigest()[:16]
    output_dir = Path(output_dir)
    output_file = output_dir / f"boroughs_{key}.parquet"
    if output_file.exists() and not refresh:
        return output_file
    client = session if session is not None else requests
    response = client.get(config.BOROUGHS_URL, params={"$limit": 5}, timeout=120)
    response.raise_for_status()
    features = response.json()["features"]
    if not features:
        raise ValueError("Borough source returned no features")
    frame = gpd.GeoDataFrame.from_features(features, crs="EPSG:4326")
    if "boroname" not in frame or frame["boroname"].isna().any() or frame.geometry.isna().any():
        raise ValueError("Borough source is missing names or geometry")
    output_dir.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output_dir, suffix=".tmp", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        frame.to_parquet(temporary, index=False)
        temporary.replace(output_file)
    finally:
        temporary.unlink(missing_ok=True)
    return output_file
