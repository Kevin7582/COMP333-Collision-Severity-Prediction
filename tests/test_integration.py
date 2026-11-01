"""Offline behavioral tests for integration; fixtures use metre-based geometry."""

import unittest
import json
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString, Point

from crashes_severity.integration.roads import RoadMatcher, normalize_name, name_similarity
from crashes_severity.integration.schema import IntegrationConfig, CRASH_COLUMNS, ROAD_COLUMNS, WEATHER_COLUMNS, MODEL_FEATURES, read_selected
from crashes_severity.integration.weather import WeatherMatcher, crash_timestamps
from crashes_severity.integration.pipeline import prepare_crashes, representative_sample, run_pipeline, file_hash
from crashes_severity.downloads.crashes import cache_crashes
from crashes_severity.downloads.roadways import cache_roadways
from crashes_severity.downloads.weather import download_station_weather

CONFIG = IntegrationConfig()
ORIGIN = gpd.GeoSeries([Point(-73.98, 40.75)], crs=4326).to_crs(CONFIG.projected_crs).iloc[0]


def roads_fixture(names, offsets=None):
    offsets = offsets if offsets is not None else [0] * len(names)
    rows = []
    for i, (name, offset) in enumerate(zip(names, offsets)):
        row = dict.fromkeys(ROAD_COLUMNS)
        row.update(OBJECTID=i + 1, Roadway_Name=name, County_Name="New York", ROUTE_ID="route",
                   FROM_MEASURE=0.0, TO_MEASURE=1.0, Roadway_Type="Road",
                   Functional_Class_Desc="Urban Local",
                   geometry=LineString([(ORIGIN.x - 100, ORIGIN.y + offset),
                                        (ORIGIN.x + 100, ORIGIN.y + offset)]))
        rows.append(row)
    return gpd.GeoDataFrame(rows, columns=ROAD_COLUMNS, geometry="geometry", crs=CONFIG.projected_crs)


def crash_fixture(name="MAIN STREET", **kwargs):
    return pd.DataFrame([dict(latitude=40.75, longitude=-73.98,
                              on_street_name=name, off_street_name=None, cross_street_name=None) | kwargs])


class RoadIntegrationTests(unittest.TestCase):
    def test_exact_match_and_projection_from_geographic_crs(self):
        matcher = RoadMatcher(roads_fixture(["MAIN STREET"]).to_crs(4326))
        row = matcher.match(crash_fixture()).iloc[0]
        self.assertEqual(row.road_OBJECTID, 1)
        self.assertEqual(row.road_name_similarity, 1)
        self.assertLess(row.road_distance_m, 0.001)

    def test_abbreviations_punctuation_ordinals_and_numeric_disagreement(self):
        self.assertEqual(normalize_name("E. 51st Street"), normalize_name("EAST 51 ST"))
        self.assertEqual(name_similarity(normalize_name("51 ST"), normalize_name("52 ST")), 0)
        row = RoadMatcher(roads_fixture(["E 51 ST"])).match(crash_fixture("East 51st Street")).iloc[0]
        self.assertEqual(row.road_name_similarity, 1)

    def test_intersection_uses_primary_street(self):
        roads = roads_fixture(["MAIN ST", "OAK AVE"])
        roads.loc[1, "geometry"] = LineString([(ORIGIN.x, ORIGIN.y - 100), (ORIGIN.x, ORIGIN.y + 100)])
        row = RoadMatcher(roads).match(crash_fixture(off_street_name="OAK AVENUE")).iloc[0]
        self.assertEqual(row.road_OBJECTID, 1)

    def test_fallback_addresses_do_not_confuse_house_and_street_numbers(self):
        for address, road in (("615 W 143 ST", "W 143RD ST"), ("39-31 65 PL", "65TH PL"),
                              ("2501 WASHINGTON AVE", "WASHINGTON AVE"), ("65 PLACE", "65TH PL")):
            row = RoadMatcher(roads_fixture([road])).match(crash_fixture(None, cross_street_name=address)).iloc[0]
            self.assertEqual(row.road_name_similarity, 1, address)
        self.assertEqual(name_similarity("E 51 ST", "W 51 ST"), 0)

    def test_intersection_without_primary_and_composite_name_are_ambiguous(self):
        matcher = RoadMatcher(roads_fixture(["MAIN ST", "OAK AVE"]))
        for crash in (crash_fixture(None, off_street_name="MAIN STREET", cross_street_name="OAK AVENUE"),
                      crash_fixture("MAIN STREET & OAK AVENUE")):
            row = matcher.match(crash).iloc[0]
            self.assertEqual(row.road_match_status, "ambiguous")
            self.assertTrue(pd.isna(row.road_OBJECTID))
            self.assertTrue(pd.notna(row.road_best_candidate_OBJECTID))

    def test_missing_names_requires_close_isolated_road(self):
        row = RoadMatcher(roads_fixture([None], [5])).match(crash_fixture(None)).iloc[0]
        self.assertEqual(row.road_match_status, "matched_distance_only")
        row = RoadMatcher(roads_fixture([None, None], [5, 8])).match(crash_fixture(None)).iloc[0]
        self.assertEqual(row.road_match_status, "ambiguous")
        row = RoadMatcher(roads_fixture([None], [20])).match(crash_fixture(None)).iloc[0]
        self.assertEqual(row.road_match_status, "low_confidence")

    def test_invalid_coordinate_and_no_candidates_preserve_rows(self):
        crashes = pd.concat([crash_fixture(latitude=0), crash_fixture(longitude=None), crash_fixture()], ignore_index=True)
        out = RoadMatcher(roads_fixture(["MAIN ST"], [100])).match(crashes)
        self.assertEqual(len(out), 3)
        self.assertEqual(out.road_match_status.tolist(), ["invalid_coordinates", "invalid_coordinates", "no_candidate"])
        self.assertTrue(out.road_OBJECTID.isna().all())

    def test_equivalent_geometry_collapses_and_conflicting_attributes_do_not(self):
        roads = roads_fixture(["MAIN ST", "MAIN ST"])
        roads.loc[1, "geometry"] = LineString(list(roads.geometry.iloc[0].coords)[::-1])
        row = RoadMatcher(roads).match(crash_fixture()).iloc[0]
        self.assertEqual(row.road_candidate_count, 1)
        self.assertEqual(row.road_equivalent_OBJECTIDs, "1,2")
        roads.loc[1, "Posted_Speed_Limit_MPH"] = 40
        row = RoadMatcher(roads).match(crash_fixture()).iloc[0]
        self.assertEqual(row.road_match_status, "ambiguous")

    def test_duplicate_id_conflict_raises(self):
        roads = roads_fixture(["MAIN ST", "OAK AVE"])
        roads["OBJECTID"] = 1
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            RoadMatcher(roads)

    def test_wrong_name_is_not_forced_and_empty_inventory_is_supported(self):
        row = RoadMatcher(roads_fixture(["OAK AVE"])).match(crash_fixture()).iloc[0]
        self.assertEqual(row.road_match_status, "low_confidence")
        row = RoadMatcher(roads_fixture([])).match(crash_fixture()).iloc[0]
        self.assertEqual(row.road_match_status, "no_candidate")

    def test_config_rejects_nonmetre_crs_and_bad_thresholds(self):
        for kwargs in ({"projected_crs": "EPSG:4326"}, {"projected_crs": "EPSG:2263"},
                       {"road_radius_m": 0}, {"road_min_score": 2}):
            with self.assertRaises(ValueError):
                IntegrationConfig(**kwargs)


def weather_fixture(times, station="A", longitude=-73.98):
    rows = []
    for time in times:
        row = dict.fromkeys(WEATHER_COLUMNS)
        row.update(STATION=station, station_id=station, DATE=time, LATITUDE=40.75,
                   LONGITUDE=longitude, temperature=10.0, visibility="16.093",
                   relative_humidity="80", wind_direction="999", temperature_Quality_Code="1", 
                   snow_depth="125", snow_depth_Quality_Code="1",snow_depth_Measurement_Code="E")
        rows.append(row)
    return pd.DataFrame(rows, columns=WEATHER_COLUMNS)


def timestamped_crash(time="12:00", date="2025-01-01", **kwargs):
    crash = crash_fixture(crash_date=date, crash_time=time, **kwargs)
    return pd.concat([crash, crash_timestamps(crash)], axis=1)


class WeatherIntegrationTests(unittest.TestCase):
    def test_dst_offsets_ambiguous_and_nonexistent_hours(self):
        crashes = pd.DataFrame({
            "crash_date": ["2025-01-01", "2025-07-01", "2025-03-09", "2025-11-02", "2025-03-09", "2025-11-02", "bad"],
            "crash_time": ["12:00", "12:00", "2:30", "1:30", "3:00", "2:00", "bad"],
        })
        out = crash_timestamps(crashes)
        self.assertEqual(out.crash_timestamp_status.tolist(), ["valid", "valid", "nonexistent_dst", "ambiguous_dst", "valid", "valid", "invalid_timestamp"])
        self.assertEqual(out.crash_timestamp_utc.dt.hour.dropna().tolist(), [17, 16, 7, 7])

    def test_prior_observation_beats_closer_future_observation(self):
        weather = weather_fixture(["2025-01-01T16:00:00Z", "2025-01-01T17:01:00Z"])
        row = WeatherMatcher(weather).match(timestamped_crash()).iloc[0]
        self.assertEqual(row.weather_time_difference_minutes, 60)
        self.assertEqual(row.weather_station_id, "A")
        self.assertEqual(row.weather_relative_humidity, 80)
        self.assertTrue(pd.isna(row.weather_wind_direction))
        self.assertEqual(row.weather_wind_direction_raw, "999")

    def test_missing_hour_tolerance_inclusive_and_no_future_fallback(self):
        matcher = WeatherMatcher(weather_fixture(["2025-01-01T15:30:00Z"]))
        self.assertEqual(matcher.match(timestamped_crash()).iloc[0].weather_time_difference_minutes, 90)
        row = matcher.match(timestamped_crash(time="12:01")).iloc[0]
        self.assertEqual(row.weather_match_status, "no_prior_observation_in_tolerance")
        self.assertTrue(pd.isna(row.weather_station_id))
        future = WeatherMatcher(weather_fixture(["2025-01-01T17:01:00Z"]))
        self.assertTrue(pd.isna(future.match(timestamped_crash()).iloc[0].weather_station_id))

    def test_nearest_station_and_next_station_when_nearest_has_gap(self):
        a = weather_fixture(["2025-01-01T14:00:00Z"], "A")
        b = weather_fixture(["2025-01-01T16:59:00Z"], "B", -73.99)
        row = WeatherMatcher(pd.concat([a, b])).match(timestamped_crash()).iloc[0]
        self.assertEqual(row.weather_station_id, "B")
        self.assertEqual(row.weather_station_rank, 2)
        a["DATE"] = "2025-01-01T16:00:00Z"
        row = WeatherMatcher(pd.concat([a, b])).match(timestamped_crash()).iloc[0]
        self.assertEqual(row.weather_station_id, "A")

    def test_duplicate_observations_choose_one_deterministically(self):
        weather = weather_fixture(["2025-01-01T17:00:00Z"] * 3)
        weather.loc[1, "temperature"] = 20
        weather.loc[2, "visibility"] = None
        matcher = WeatherMatcher(weather)
        out = matcher.match(timestamped_crash())
        other = WeatherMatcher(weather.iloc[::-1]).match(timestamped_crash())
        self.assertEqual(len(out), 1)
        self.assertEqual(out.iloc[0].weather_duplicate_count, 3)
        self.assertTrue(out.iloc[0].weather_duplicate_conflict)
        self.assertEqual(out.iloc[0].weather_temperature, other.iloc[0].weather_temperature)

    def test_station_id_mismatch_and_station_moves_raise(self):
        weather = weather_fixture(["2025-01-01T17:00:00Z"])
        weather["station_id"] = "B"
        with self.assertRaisesRegex(ValueError, "disagrees"):
            WeatherMatcher(weather)
        weather = weather_fixture(["2025-01-01T16:00:00Z", "2025-01-01T17:00:00Z"])
        weather.loc[1, "LONGITUDE"] = -74.1
        with self.assertRaisesRegex(ValueError, "changes location"):
            WeatherMatcher(weather)

    def test_metadata_fallback_and_outside_distance_limit(self):
        weather = weather_fixture(["2025-01-01T17:00:00Z"])
        weather[["LATITUDE", "LONGITUDE"]] = float("nan")
        metadata = pd.DataFrame([dict(station_id="A", latitude=40.75, longitude=-73.98)])
        row = WeatherMatcher(weather, station_metadata=metadata).match(timestamped_crash()).iloc[0]
        self.assertEqual(row.weather_match_status, "matched")
        far = WeatherMatcher(weather_fixture(["2025-01-01T17:00:00Z"], longitude=-75))
        self.assertEqual(far.match(timestamped_crash()).iloc[0].weather_match_status, "no_station_within_radius")

    def test_all_missing_measurements_and_invalid_crash_are_unmatched(self):
        weather = weather_fixture(["2025-01-01T17:00:00Z"])
        weather[["temperature", "visibility", "relative_humidity"]] = None
        matcher = WeatherMatcher(weather)
        self.assertEqual(matcher.match(timestamped_crash()).iloc[0].weather_match_status, "no_prior_observation_in_tolerance")
        self.assertEqual(matcher.match(timestamped_crash(latitude=0)).iloc[0].weather_match_status, "invalid_coordinates")
        self.assertEqual(matcher.match(timestamped_crash(time="bad")).iloc[0].weather_match_status, "invalid_timestamp")

    def test_snow_depth_integration(self):
        weather = weather_fixture(["2025-01-01T17:00:00Z"])

        weather.loc[0, "snow_depth"] = "125"

        matcher = WeatherMatcher(weather)
        result = matcher.match(timestamped_crash())

        row = result.iloc[0]

        # Snow depth is successfully integrated
        self.assertEqual(row.weather_snow_depth, 125.0)

        # Original measurement is preserved
        self.assertEqual(row.weather_snow_depth_raw, "125")

        # Quality and measurement metadata are preserved
        self.assertEqual(
            row.weather_snow_depth_Quality_Code, "1"
        )
        self.assertEqual(
            row.weather_snow_depth_Measurement_Code, "E"
        )

        # Negative snow depth should be invalid
        weather.loc[0, "snow_depth"] = "-5"

        result = WeatherMatcher(weather).match(timestamped_crash())
        row = result.iloc[0]

        self.assertTrue(pd.isna(row.weather_snow_depth))
        self.assertEqual(row.weather_snow_depth_raw, "-5")


def full_crash_fixture():
    row = dict.fromkeys(CRASH_COLUMNS)
    row.update(crash_fixture().iloc[0].to_dict())
    row.update(crash_id=1, crash_date="2025-01-01", crash_time="12:00", borough="MANHATTAN",
               number_of_persons_injured=0, number_of_persons_killed=0)
    return pd.DataFrame([row])


class PipelineTests(unittest.TestCase):
    def test_target_uses_known_counts_and_preserves_unknowns(self):
        rows = []
        for i, (injury, death) in enumerate([(0, 0), (1, 0), (None, 1), (None, 0), (-1, 0), (0.5, 0)]):
            row = full_crash_fixture().iloc[0].to_dict()
            row.update(crash_id=i, number_of_persons_injured=injury, number_of_persons_killed=death)
            rows.append(row)
        out = prepare_crashes(pd.DataFrame(rows))
        self.assertEqual(out.severity_target[:3].tolist(), [0, 1, 1])
        self.assertTrue(out.severity_target[3:].isna().all())
        self.assertFalse(any("injured" in c or "killed" in c or "contributing_factor" in c for c in MODEL_FEATURES))

    def test_duplicate_crash_ids_wrong_year_and_missing_columns_fail(self):
        crashes = full_crash_fixture()
        with self.assertRaisesRegex(ValueError, "unique"):
            prepare_crashes(pd.concat([crashes, crashes]))
        crashes["crash_date"] = "2024-01-01"
        with self.assertRaisesRegex(ValueError, "another year"):
            prepare_crashes(crashes)
        with self.assertRaisesRegex(ValueError, "missing required"):
            prepare_crashes(crashes.drop(columns="latitude"))

    def test_sampling_is_reproducible_and_covers_strata(self):
        rows = pd.concat([full_crash_fixture()] * 200, ignore_index=True)
        rows["crash_id"] = range(200)
        rows.loc[100:, "borough"] = "QUEENS"
        crashes = prepare_crashes(rows)
        config = IntegrationConfig(sample_size=20)
        first = representative_sample(crashes, config)
        second = representative_sample(crashes.iloc[::-1], config)
        self.assertEqual(first.crash_id.tolist(), second.crash_id.tolist())
        self.assertEqual(len(first), 20)
        self.assertEqual(first.borough.nunique(), 2)

    def test_schema_validation_rejects_wrong_physical_type(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "bad.parquet"
            frame = full_crash_fixture()
            frame["latitude"] = "not a number"
            frame.to_parquet(path)
            with self.assertRaisesRegex(ValueError, "unsupported type"):
                read_selected(path, CRASH_COLUMNS)

    def test_end_to_end_parquet_preserves_rows_raw_files_and_unmatched_crashes(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            raw = root / "raw"
            raw.mkdir()
            crashes = pd.concat([full_crash_fixture()] * 2, ignore_index=True)
            crashes["crash_id"] = [1, 2]
            crashes.loc[1, "latitude"] = 0
            crash_path, road_path, weather_path = [raw / name for name in ("crashes.parquet", "roads.parquet", "weather.parquet")]
            crashes.to_parquet(crash_path, index=False)
            roads_fixture(["MAIN ST"]).to_parquet(road_path, index=False)
            weather_fixture(["2025-01-01T17:00:00Z"]).to_parquet(weather_path, index=False)
            paths = [crash_path, road_path, weather_path]
            before = [file_hash(p) for p in paths]
            report = run_pipeline(crash_path, road_path, [weather_path], output_dir=root / "integrated")
            self.assertEqual({p.name for p in (root / "integrated").iterdir()},
                             {"collisions_2025.parquet", "validation.json", "manifest.json"})

            out = pd.read_parquet(root / "integrated/collisions_2025.parquet")

            self.assertEqual(out.crash_id.tolist(), [1, 2])
            self.assertEqual(report["road_match_percent"], 50)
            self.assertEqual(report["weather_match_percent"], 50)
            self.assertEqual(before, [file_hash(p) for p in paths])

            # Verify the snow_depth column exists in the integrated dataset
            self.assertIn("weather_snow_depth", out.columns)
            self.assertIn("weather_snow_depth_raw", out.columns)

            # Verify snow_depth is correctly integrated for the matched crash
            self.assertEqual(out.loc[0, "weather_snow_depth"], 125.0)
            self.assertEqual(out.loc[0, "weather_snow_depth_raw"], "125")

            # Verify snow_depth quality and measurement metadata
            self.assertEqual(
                out.loc[0, "weather_snow_depth_Quality_Code"], "1"
            )
            self.assertEqual(
                out.loc[0, "weather_snow_depth_Measurement_Code"], "E"
            )

            # Verify unmatched crash has no road or weather information
            self.assertTrue(pd.isna(out.loc[1, "road_OBJECTID"]))
            self.assertTrue(pd.isna(out.loc[1, "weather_station_id"]))
            self.assertTrue(pd.isna(out.loc[1, "weather_snow_depth"]))
            self.assertTrue(pd.isna(out.loc[1, "weather_snow_depth_raw"]))
            saved = {p.name: file_hash(p) for p in (root / "integrated").iterdir()}
            for output in (root / "sample_only", root / "integrated"):
                terminal = StringIO()
                with redirect_stdout(terminal):
                    sample_report = run_pipeline(crash_path, road_path, [weather_path],
                                                 output_dir=output, sample_only=True)
                self.assertEqual(sample_report, report)
                self.assertIn('"crash_rows": 2', terminal.getvalue())
                self.assertIn('"missing_percent"', terminal.getvalue())
                self.assertNotIn("Integrating all", terminal.getvalue())
            self.assertFalse((root / "sample_only").exists())
            self.assertEqual(saved, {p.name: file_hash(p) for p in (root / "integrated").iterdir()})
            self.assertEqual(before, [file_hash(p) for p in paths])
            dumps = json.dumps
            def fail_report(payload, *args, **kwargs):
                if isinstance(payload, dict) and "crash_rows" in payload:
                    raise RuntimeError("report serialization failed")
                return dumps(payload, *args, **kwargs)
            # The new Parquet has already been staged when the report fails.
            with patch('crashes_severity.integration.pipeline.json.dumps', side_effect=fail_report):
                with self.assertRaisesRegex(RuntimeError, "report serialization failed"):
                    run_pipeline(crash_path, road_path, [weather_path], output_dir=root / "integrated")
            self.assertEqual(saved, {p.name: file_hash(p) for p in (root / "integrated").iterdir()})
            with self.assertRaisesRegex(ValueError, "raw input directory"):
                run_pipeline(crash_path, road_path, [weather_path], output_dir=raw)

    def test_notebook_runs_collection_and_real_integration_offline(self):
        notebook = json.loads((Path(__file__).resolve().parents[1] / "COMP_333_Project_phase_1.ipynb").read_text())
        crashes = pd.concat([full_crash_fixture()] * 2, ignore_index=True)
        crashes["crash_id"] = [1, 2]
        crashes.loc[1, ["crash_date", "crash_time"]] = ["2025-12-31", "23:00"]
        responses = []
        for timestamp in ["2025-01-01T17:00:00Z", "2026-01-01T04:00:00Z"]:
            buffer = BytesIO()
            weather_fixture([timestamp], station="US001").to_parquet(buffer, index=False)
            responses.append(Mock(status_code=200, content=buffer.getvalue()))
        stations = pd.DataFrame([dict(station_id="US001", name="Sample", borough="Manhattan")])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            env = {"display": lambda value: None}
            with patch('crashes_severity.downloads.crashes.download_crashes', return_value=crashes), \
                 patch('crashes_severity.downloads.roadways.download_roadways', return_value=roads_fixture(["MAIN ST"])), \
                 patch('crashes_severity.downloads.weather.discover_nyc_stations', return_value=stations), \
                 patch('crashes_severity.downloads.weather.requests.get', side_effect=responses), \
                 patch('crashes_severity.integration.pipeline.run_pipeline',
                       side_effect=lambda *args: run_pipeline(*args, output_dir=root / 'integrated')):
                for cell in notebook['cells']:
                    if cell['cell_type'] != 'code':
                        continue
                    source = ''.join(cell['source'])
                    exec(source, env)
                    if source.startswith('import time'):
                        env['cache_crashes'] = lambda: cache_crashes(root / 'crashes')
                        env['cache_roadways'] = lambda: cache_roadways(root / 'roads')
                        env['download_station_weather'] = lambda stations: download_station_weather(stations, root / 'weather')
            self.assertEqual(env['integration_validation']['integrated_rows'], 2)
            self.assertEqual(env['integration_validation']['weather_match_percent'], 100)

    def test_notebook_collection_errors_and_empty_weather_stop_integration(self):
        notebook = json.loads((Path(__file__).resolve().parents[1] / "COMP_333_Project_phase_1.ipynb").read_text())
        final_cell = ''.join(notebook['cells'][-1]['source'])
        for result in [Mock(errors=[('US001', 2025, 'failed')], files=[]), Mock(errors=[], files=[])]:
            with patch('crashes_severity.integration.pipeline.run_pipeline') as integration:
                with self.assertRaises(RuntimeError):
                    exec(final_cell, {'weather_download': result})
                integration.assert_not_called()

    def test_cli_uses_configured_or_explicit_weather_without_git(self):
        from crashes_severity.integration.__main__ import main, ROOT, source_config
        weather = [Path('current-window.parquet')]
        for explicit in ([], ['--weather', str(weather[0])]):
            argv = ['integration', '--crashes', 'crashes.parquet', '--roads', 'roads.parquet', '--sample-only', *explicit]
            with self.subTest(explicit=bool(explicit)), patch('sys.argv', argv), \
                 patch('subprocess.check_output', side_effect=AssertionError('Git must not be queried')), \
                 patch('crashes_severity.integration.__main__.cached_weather_files', return_value=weather) as discover, \
                 patch('crashes_severity.integration.__main__.run_pipeline') as integration:
                main()
                self.assertEqual(integration.call_args.args[2], weather)
                self.assertTrue(integration.call_args.kwargs['sample_only'])
                if explicit:
                    discover.assert_not_called()
                else:
                    discover.assert_called_once_with(ROOT / source_config.WEATHER_OUTPUT_DIR)


if __name__ == "__main__":
    unittest.main()
