"""Offline regression checks for the extracted notebook workflow."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import duckdb
import pandas as pd
from shapely.geometry import box, mapping

from crashes_severity.downloads.crashes import download_crashes
from crashes_severity.downloads.roadways import download_roadways
from crashes_severity.downloads.weather import (
    discover_nyc_stations,
    download_station_weather,
    open_weather_dataset,
    cached_weather_files,
)
from crashes_severity.processing import iter_weather_batches


def response(*, payload=None, text="", content=b"", status=200):
    result = Mock(status_code=status, text=text, content=content)
    result.json.return_value = payload
    return result


class DataWorkflowTests(unittest.TestCase):
    def test_crashes_pagination_caps_requests_and_preserves_order(self):
        client = Mock()
        client.get.side_effect = [
            response(payload=[{"total": "60000"}]),
            response(text="collision_id\n1\n2\n"),
            response(text="collision_id\n3\n"),
        ]
        result = download_crashes(max_rows=50_001, session=client)
        self.assertEqual(result.crash_id.tolist(), [1, 2, 3])
        self.assertNotIn("collision_id", result.columns)
        calls = client.get.call_args_list
        self.assertEqual(calls[1].kwargs["params"]["$limit"], 50_000)
        self.assertEqual(calls[2].kwargs["params"]["$limit"], 1)
        self.assertEqual(calls[2].kwargs["params"]["$offset"], 50_000)
        self.assertEqual(calls[2].kwargs["params"]["$order"], "collision_id")

    def test_no_crashes_returns_empty_frame(self):
        client = Mock()
        client.get.return_value = response(payload=[{"total": "0"}])
        self.assertTrue(download_crashes(session=client).empty)
        self.assertEqual(client.get.call_count, 1)

    def test_station_discovery_filters_state_country_and_borough(self):
        client = Mock()
        station_csv = (
            "US001,40.5,-74,1,NY,Inside\n"
            "US002,40.5,-75,1,NY,Outside\n"
            "US003,40.5,-74,1,NJ,Wrong state\n"
            "CA001,40.5,-74,1,NY,Wrong country\n"
            "US004,invalid,-74,1,NY,Invalid coordinates\n"
        )
        client.get.side_effect = [
            response(content=station_csv.encode()),
            response(payload={"features": [{
                "geometry": mapping(box(-74.2, 40.4, -73.8, 40.6)),
                "properties": {"boroname": "Test borough"},
            }]}),
        ]
        stations = discover_nyc_stations(session=client)
        self.assertEqual(stations.station_id.tolist(), ["US001"])
        self.assertEqual(stations.borough.tolist(), ["Test borough"])

    def test_weather_date_filter_cache_and_lazy_processing(self):
        stations = pd.DataFrame([{
            "station_id": "US001", "name": "Sample", "borough": "Manhattan"
        }])
        observations = pd.DataFrame({
            "DATE": ["2024-01-01", "2024-01-02", "2024-01-02", "2024-01-03"],
            "value": [0, 1, 1, 2],
            "snow_depth": [0, 25, 25, 40],  # Changed 30 to 25
        })
        buffer = BytesIO()
        observations.to_parquet(buffer, index=False)
        client = Mock()
        client.get.return_value = response(content=buffer.getvalue())

        with TemporaryDirectory() as directory:
            result = download_station_weather(
                stations, directory, "2024-01-02", "2024-01-03", session=client
            )
            self.assertEqual(result.errors, [])
            self.assertEqual(len(result.files), 1)

            saved = pd.read_parquet(result.files[0])
            self.assertEqual(len(saved), 2)
            self.assertEqual(saved.station_name.tolist(), ["Sample", "Sample"])

            # NEW: Verify snow_depth is preserved in the downloaded data
            self.assertIn("snow_depth", saved.columns)
            self.assertEqual(saved.snow_depth.tolist(), [25, 25])

            download_station_weather(
                stations, directory, "2024-01-02", "2024-01-03", session=client
            )
            self.assertEqual(client.get.call_count, 1)

            with duckdb.connect() as connection:
                weather = open_weather_dataset(result.files, connection)
                batches = list(iter_weather_batches(weather))
                self.assertEqual(sum(len(batch) for batch in batches), 1)

    def test_weather_missing_years_and_failures_are_reported(self):
        stations = pd.DataFrame([{
            "station_id": "US001", "name": "Sample", "borough": "Manhattan"
        }])
        failure = response(status=500)
        failure.raise_for_status.side_effect = RuntimeError("server failure")
        client = Mock()
        client.get.side_effect = [response(status=404), failure]
        with TemporaryDirectory() as directory:
            result = download_station_weather(
                stations, directory, "2023-01-01", "2025-01-01", session=client
            )
        self.assertEqual(result.files, [])
        self.assertEqual(result.errors, [("US001", 2024, "server failure")])

    def test_weather_year_end_window_cache_keys_and_legacy_preservation(self):
        stations = pd.DataFrame([dict(station_id="US001", name="Sample", borough="Manhattan")])
        payloads = []
        for dates in (["2025-12-30T23:00:00", "2025-12-31T23:00:00"],
                      ["2026-01-01T04:00:00", "2026-01-02T00:00:00"]):
            buffer = BytesIO()
            pd.DataFrame({"DATE": dates}).to_parquet(buffer, index=False)
            payloads.append(response(content=buffer.getvalue()))
        client = Mock()
        client.get.side_effect = [*payloads, payloads[1]]
        with TemporaryDirectory() as directory:
            legacy = Path(directory) / "GHCNh_US001_2025.parquet"
            legacy.write_bytes(b"old unkeyed cache must not be read or replaced")
            result = download_station_weather(stations, directory, "2025-01-01", "2026-01-02", session=client)
            self.assertEqual(result.errors, [])
            self.assertEqual(client.get.call_count, 2)
            self.assertEqual(legacy.read_bytes(), b"old unkeyed cache must not be read or replaced")
            self.assertEqual(pd.read_parquet(result.files[0]).DATE.tolist(),
                             ["2025-12-30T23:00:00", "2025-12-31T23:00:00"])
            self.assertEqual(pd.read_parquet(result.files[1]).DATE.tolist(), ["2026-01-01T04:00:00"])
            reused = download_station_weather(stations, directory, "2025-01-01T00:00:00Z", "2026-01-02", session=client)
            self.assertEqual(reused.files, result.files)
            self.assertEqual(client.get.call_count, 2)
            self.assertEqual(cached_weather_files(directory, "2025-01-01", "2026-01-02"), result.files)
            extended = download_station_weather(stations, directory, "2025-01-01", "2026-01-03", session=client)
            self.assertEqual(extended.files[0], result.files[0])  # Unchanged full 2025 window.
            self.assertNotEqual(extended.files[1], result.files[1])
            self.assertEqual(client.get.call_count, 3)

    def test_failed_weather_cache_write_is_not_reused_on_retry(self):
        stations = pd.DataFrame([dict(station_id="US001", name="Sample", borough="Manhattan")])
        buffer = BytesIO()
        pd.DataFrame({"DATE": ["2025-12-31T23:00:00"]}).to_parquet(buffer, index=False)
        client = Mock()
        client.get.return_value = response(content=buffer.getvalue())
        with TemporaryDirectory() as directory:
            with patch.object(pd.DataFrame, "to_parquet", side_effect=RuntimeError("write failed")):
                result = download_station_weather(stations, directory, "2025-01-01", "2026-01-01", session=client)
            self.assertEqual(result.files, [])
            self.assertEqual(len(result.errors), 1)
            self.assertEqual(list(Path(directory).iterdir()), [])
            result = download_station_weather(stations, directory, "2025-01-01", "2026-01-01", session=client)
            self.assertTrue(result.files[0].is_file())
            self.assertEqual(client.get.call_count, 2)

    def test_roadway_id_batches_and_geometry(self):
        feature = {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[-74, 40], [-73, 41]]},
            "properties": {"OBJECTID": 1},
        }
        client = Mock()
        client.get.return_value = response(payload={
            "objectIdFieldName": "OBJECTID", "objectIds": [3, 1, 2]
        })
        features = [
            {**feature, "properties": {"OBJECTID": i}} for i in (1, 2, 3)
        ]
        client.post.side_effect = [
            response(payload={"features": features[:2]}),
            response(payload={"features": features[2:]}),
        ]
        roads = download_roadways(session=client, batch_size=2)
        self.assertEqual(roads.OBJECTID.tolist(), [1, 2, 3])
        self.assertEqual(roads.crs.to_epsg(), 4326)
        self.assertEqual(
            client.get.call_args.args[0],
            "https://gis.dot.ny.gov/hostingny/rest/services/Roadways/RoadwayDataViewer/FeatureServer/6/query",
        )
        self.assertEqual(client.post.call_args.kwargs["data"]["outFields"], "*")
        self.assertEqual(client.post.call_args_list[1].kwargs["data"]["objectIds"], "3")

    def test_roadway_partial_batch_cannot_succeed_silently(self):
        client = Mock()
        client.get.return_value = response(payload={"objectIds": [1, 2]})
        client.post.return_value = response(payload={"features": [{
            "properties": {"OBJECTID": 1}, "geometry": None
        }]})
        with self.assertRaisesRegex(RuntimeError, "Incomplete roadway batch"):
            download_roadways(session=client)

    def test_roadway_transfer_limit_splits_batch(self):
        client = Mock()
        client.get.return_value = response(payload={"objectIds": [1, 2]})
        features = [{"properties": {"OBJECTID": i}, "geometry": None} for i in (1, 2)]
        client.post.side_effect = [
            response(payload={"features": features[:1], "exceededTransferLimit": True}),
            response(payload={"features": features[:1]}),
            response(payload={"features": features[1:]}),
        ]
        self.assertEqual(len(download_roadways(session=client)), 2)

    def test_no_roadway_matches_returns_empty_geodataframe(self):
        client = Mock()
        client.get.return_value = response(payload={"objectIds": None})
        roads = download_roadways(session=client)
        self.assertTrue(roads.empty)
        self.assertEqual(roads.crs.to_epsg(), 4326)
        client.post.assert_not_called()

    def test_roadway_service_errors_are_not_silently_empty(self):
        client = Mock()
        client.get.return_value = response(payload={"error": {"message": "Invalid query"}})
        with self.assertRaises(RuntimeError):
            download_roadways(session=client)

    def test_weather_different_snow_depth_values_are_preserved(self):
        observations = pd.DataFrame({
            "DATE": ["2024-01-02", "2024-01-02"],
            "snow_depth": [25, 30],
        })

        with duckdb.connect() as connection:
            weather = connection.from_df(observations)
            batches = list(iter_weather_batches(weather))

            self.assertEqual(sum(len(batch) for batch in batches), 2)

if __name__ == "__main__":
    unittest.main()
