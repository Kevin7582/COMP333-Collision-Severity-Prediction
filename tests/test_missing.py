"""Offline checks for the Part D missing-value rules (synthetic data only)."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import numpy as np
import pandas as pd
from shapely.geometry import box, mapping

from crashes_severity.preparation.missing import (
    NO_SECOND_VEHICLE, UNKNOWN, UNMATCHED, fetch_borough_boundaries, handle_missing,
    run_missing_value_step,
)

# One square "borough" inside the NYC bounds used by the integration.
QUEENS = box(-73.95, 40.70, -73.80, 40.80)
BOROUGHS = [(QUEENS, "QUEENS")]


def crash(**values):
    row = {
        "crash_id": "a", "latitude": 40.75, "longitude": -73.90, "borough": "QUEENS",
        "vehicle_type_code1": "Sedan", "vehicle_type_code2": "Taxi",
        "contributing_factor_vehicle_2": "Unspecified",
        "road_match_status": "matched_name_distance",
        "road_Roadway_Type": "Road", "road_Functional_Class_Desc": "Local",
        "weather_temperature": 10.0, "weather_visibility": 16.0,
        "weather_wind_speed": 3.0, "weather_relative_humidity": 60.0,
    }
    row.update(values)
    return row


def frame(*rows):
    return pd.DataFrame(list(rows))


class MissingValueTests(unittest.TestCase):
    def test_zero_coordinates_become_missing_and_are_flagged(self):
        result = handle_missing(frame(crash(latitude=0.0, longitude=0.0), crash()), BOROUGHS)
        self.assertTrue(np.isnan(result.data.loc[0, "latitude"]))
        self.assertTrue(np.isnan(result.data.loc[0, "longitude"]))
        self.assertEqual(result.data["location_was_zero"].tolist(), [1, 0])
        self.assertEqual(result.data.loc[1, "latitude"], 40.75)

    def test_borough_filled_from_coordinates_otherwise_unknown(self):
        rows = frame(
            crash(borough="BROOKLYN"),                                  # recorded: unchanged
            crash(borough=None),                                        # inside QUEENS: filled
            crash(borough=None, latitude=0.0, longitude=0.0),           # no location
            crash(borough=None, latitude=40.50, longitude=-74.20),      # in NYC bounds, no borough
            crash(borough="  "),                                        # blank text is missing too
        )
        data = handle_missing(rows, BOROUGHS).data
        self.assertEqual(data["borough"].tolist(), ["BROOKLYN", "QUEENS", UNKNOWN, UNKNOWN, "QUEENS"])
        self.assertEqual(data["borough_source"].tolist(),
                         ["original", "coordinates", "unknown", "unknown", "coordinates"])

    def test_second_vehicle_uses_second_contributing_factor(self):
        rows = frame(
            crash(vehicle_type_code2=None, contributing_factor_vehicle_2=None),
            crash(vehicle_type_code2=None, contributing_factor_vehicle_2="Following Too Closely"),
            crash(vehicle_type_code2="Bus", contributing_factor_vehicle_2=None),
        )
        data = handle_missing(rows, BOROUGHS).data
        self.assertEqual(data["vehicle_type_code2"].tolist(), [NO_SECOND_VEHICLE, UNKNOWN, "Bus"])

    def test_first_vehicle_and_road_categories(self):
        rows = frame(
            crash(vehicle_type_code1=None, road_match_status="ambiguous",
                  road_Roadway_Type=None, road_Functional_Class_Desc=None),
            crash(road_Functional_Class_Desc=None),  # matched road without this attribute
        )
        data = handle_missing(rows, BOROUGHS).data
        self.assertEqual(data["vehicle_type_code1"].tolist(), [UNKNOWN, "Sedan"])
        self.assertEqual(data["road_Roadway_Type"].tolist(), [UNMATCHED, "Road"])
        self.assertEqual(data["road_Functional_Class_Desc"].tolist(), [UNMATCHED, UNKNOWN])

    def test_weather_is_flagged_not_filled(self):
        data = handle_missing(frame(crash(weather_temperature=np.nan), crash()), BOROUGHS).data
        self.assertTrue(np.isnan(data.loc[0, "weather_temperature"]))
        self.assertEqual(data["weather_temperature_missing"].tolist(), [1, 0])
        self.assertEqual(data["weather_visibility_missing"].tolist(), [0, 0])

    def test_input_untouched_rows_kept_and_report_counts(self):
        rows = frame(crash(latitude=0.0, longitude=0.0, borough=None), crash(borough=None))
        original = rows.copy()
        result = handle_missing(rows, BOROUGHS)
        pd.testing.assert_frame_equal(rows, original)
        self.assertEqual(len(result.data), 2)
        self.assertEqual(result.summary.loc["borough", "missing_before"], 2)
        self.assertEqual(result.summary.loc["borough", "missing_after"], 0)
        self.assertEqual(result.summary.loc["latitude", "missing_after"], 1)
        rules = result.rules.set_index(["column", "rule"])["rows"]
        self.assertEqual(rules["borough", "filled from coordinates (point in borough boundary)"], 1)
        self.assertEqual(rules["borough", "no usable location -> UNKNOWN"], 1)

    def test_vehicle2_evidence_counts_missing_combinations(self):
        rows = frame(
            crash(vehicle_type_code2=None, contributing_factor_vehicle_2=None),
            crash(vehicle_type_code2=None, contributing_factor_vehicle_2="Unspecified"),
            crash(),
        )
        evidence = handle_missing(rows, BOROUGHS).vehicle2_evidence
        self.assertEqual(evidence.loc[True, True], 1)
        self.assertEqual(evidence.loc[True, False], 1)
        self.assertEqual(evidence.loc[False, False], 1)

    def test_run_step_reads_and_writes_files_without_changing_input(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "integrated.parquet"
            frame(crash(latitude=0.0, longitude=0.0), crash(borough=None)).to_parquet(source, index=False)
            before = source.read_bytes()
            result = run_missing_value_step(source, root / "prepared" / "out.parquet", boroughs=BOROUGHS)
            saved = pd.read_parquet(root / "prepared" / "out.parquet")
            self.assertEqual(len(saved), 2)
            self.assertEqual(saved["borough"].tolist(), ["QUEENS", "QUEENS"])
            self.assertEqual(saved["location_was_zero"].tolist(), [1, 0])
            self.assertEqual(len(result.data), 2)
            self.assertEqual(source.read_bytes(), before)

    def test_missing_required_column_fails(self):
        with self.assertRaisesRegex(ValueError, "missing required fields: borough"):
            handle_missing(frame(crash()).drop(columns="borough"), BOROUGHS)

    def test_borough_download_uses_uppercase_names(self):
        client = Mock()
        client.get.return_value.json.return_value = {"features": [
            {"geometry": mapping(QUEENS), "properties": {"boroname": "Staten Island"}},
        ]}
        boroughs = fetch_borough_boundaries(session=client)
        self.assertEqual(boroughs[0][1], "STATEN ISLAND")
        self.assertTrue(boroughs[0][0].equals(QUEENS))


if __name__ == "__main__":
    unittest.main()
