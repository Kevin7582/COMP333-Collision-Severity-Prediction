"""Download the NYC roadway inventory from its ArcGIS endpoint."""

import geopandas as gpd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from collision_severity import config


def download_roadways(*, session=None, batch_size=500):
    """Download and verify every matching roadway, in EPSG:4326.

    Query IDs first so a short feature response cannot silently end the download.
    Transient HTTP failures are retried; incomplete batches raise an error.
    """
    if not 1 <= batch_size <= 1000:
        raise ValueError("batch_size must be between 1 and 1000")
    if session is not None:
        return _download_roadways(session, batch_size)
    with requests.Session() as client:
        retry = Retry(
            total=3,
            backoff_factor=1,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET", "POST"}),
        )
        client.mount("https://", HTTPAdapter(max_retries=retry))
        return _download_roadways(client, batch_size)


def _checked_json(response):
    response.raise_for_status()
    data = response.json()
    if "error" in data:
        raise RuntimeError(f"Roadway service error: {data['error']}")
    return data


def _download_roadways(client, batch_size):
    selection = {
        "where": "1=1",
        "geometry": config.NYC_BOUNDING_BOX,
        "geometryType": "esriGeometryEnvelope",
        "inSR": "4326",
        "spatialRel": "esriSpatialRelIntersects",
    }
    data = _checked_json(client.get(
        config.ROADWAYS_URL,
        params={**selection, "returnIdsOnly": "true", "f": "json"},
        timeout=120,
    ))
    if "objectIds" not in data:
        raise RuntimeError("Roadway service did not return a matching record ID list")
    object_ids = sorted(set(data["objectIds"] or []))
    id_field = data.get("objectIdFieldName", "OBJECTID")
    fields = list(dict.fromkeys([*config.ROADWAY_FIELDS.split(","), id_field]))
    expected = len(object_ids)
    print(f"Expected roadways: {expected:,}")

    def fetch_batch(ids):
        # POST avoids URL length limits when submitting hundreds of IDs.
        result = _checked_json(client.post(
            config.ROADWAYS_URL,
            data={
                "objectIds": ",".join(map(str, ids)),
                "outFields": ",".join(fields),
                "returnGeometry": "true",
                "outSR": "4326",
                "f": "geojson",
            },
            timeout=120,
        ))
        features = result.get("features", [])
        returned = [feature.get("properties", {}).get(id_field) for feature in features]
        if len(returned) == len(ids) and set(returned) == set(ids):
            return features
        if result.get("exceededTransferLimit") and len(ids) > 1:
            middle = len(ids) // 2
            return fetch_batch(ids[:middle]) + fetch_batch(ids[middle:])
        raise RuntimeError(
            f"Incomplete roadway batch after {len(all_features):,}/{expected:,} records: "
            f"requested {len(ids)} IDs, received {len(features)} features "
            f"({len(set(ids) - set(returned))} missing IDs). Rerun the roadway cell."
        )

    all_features = []
    for offset in range(0, expected, batch_size):
        all_features.extend(fetch_batch(object_ids[offset:offset + batch_size]))
        print(f"Downloaded: {len(all_features):,}/{expected:,}")
    if not all_features:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    roads = gpd.GeoDataFrame.from_features(all_features, crs="EPSG:4326")
    print(f"Complete: verified all {len(roads):,} roadways")
    return roads
