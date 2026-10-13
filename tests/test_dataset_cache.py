"""Check local cache reuse, DuckDB queries, and roadway geometry preservation."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import duckdb
import geopandas as gpd
import pandas as pd
from shapely.geometry import LineString

from crashes_severity.downloads.crashes import cache_crashes, open_crashes_dataset
from crashes_severity.downloads.roadways import cache_roadways, open_roadways_dataset


class DatasetCacheTests(unittest.TestCase):
    def test_crashes_cache_reuse_query_changes_and_refresh(self):
        frame = pd.DataFrame({"crash_id": [1, 2], "borough": ["BRONX", "QUEENS"]})
        with TemporaryDirectory() as directory, patch(
            'crashes_severity.downloads.crashes.download_crashes', return_value=frame
        ) as download:
            file = cache_crashes(directory)
            self.assertTrue(file.is_file())
            self.assertEqual(cache_crashes(directory), file)
            self.assertEqual(download.call_count, 1)
            with duckdb.connect() as connection:
                crashes = open_crashes_dataset(file, connection)
                self.assertEqual(crashes.count('*').fetchone()[0], 2)
                selected = crashes.filter("borough = 'BRONX'").df()
                self.assertEqual(selected.crash_id.tolist(), [1])
            changed_query_file = cache_crashes(directory, max_rows=1)
            self.assertNotEqual(changed_query_file, file)
            cache_crashes(directory, refresh=True)
            self.assertEqual(download.call_count, 3)

    def test_empty_crashes_cache_can_be_queried(self):
        with TemporaryDirectory() as directory, patch(
            'crashes_severity.downloads.crashes.download_crashes', return_value=pd.DataFrame()
        ):
            file = cache_crashes(directory)
            with duckdb.connect() as connection:
                crashes = open_crashes_dataset(file, connection)
                self.assertEqual(crashes.count('*').fetchone()[0], 0)
                self.assertEqual(crashes.columns, ['crash_id'])

    def test_roadways_cache_preserves_geometry_and_supports_duckdb(self):
        geometry = LineString([(-74, 40.5), (-73.9, 40.6)])
        frame = gpd.GeoDataFrame(
            {"OBJECTID": [1], "NUM_LANES": [2]}, geometry=[geometry], crs='EPSG:4326'
        )
        with TemporaryDirectory() as directory, patch(
            'crashes_severity.downloads.roadways.download_roadways', return_value=frame
        ) as download:
            file = cache_roadways(directory)
            self.assertEqual(cache_roadways(directory), file)
            download.assert_called_once()
            restored = gpd.read_parquet(file)
            self.assertEqual(restored.crs.to_epsg(), 4326)
            self.assertTrue(restored.geometry.iloc[0].equals(geometry))
            with duckdb.connect() as connection:
                roads = open_roadways_dataset(file, connection)
                self.assertEqual(roads.count('*').fetchone()[0], 1)
                self.assertEqual(roads.project('OBJECTID, NUM_LANES').df().NUM_LANES.tolist(), [2])
                self.assertIn('geometry', roads.columns)
            with patch('crashes_severity.downloads.roadways.config.NYC_BOUNDING_BOX', 'different'):
                self.assertNotEqual(cache_roadways(directory), file)

    def test_failed_refresh_preserves_previous_roadways_cache(self):
        frame = gpd.GeoDataFrame(
            {"OBJECTID": [1]}, geometry=[LineString([(0, 0), (1, 1)])], crs='EPSG:4326'
        )
        with TemporaryDirectory() as directory, patch(
            'crashes_severity.downloads.roadways.download_roadways', return_value=frame
        ) as download:
            file = cache_roadways(directory)
            original_bytes = file.read_bytes()
            download.side_effect = RuntimeError('Incomplete roadway batch')
            with self.assertRaisesRegex(RuntimeError, 'Incomplete roadway batch'):
                cache_roadways(directory, refresh=True)
            self.assertEqual(file.read_bytes(), original_bytes)
            self.assertEqual(len(list(Path(directory).glob('*.parquet'))), 1)

    def test_failed_write_leaves_no_cache_or_temporary_file(self):
        frame = Mock()
        frame.empty = False
        frame.to_parquet.side_effect = RuntimeError('write failed')
        with TemporaryDirectory() as directory, patch(
            'crashes_severity.downloads.crashes.download_crashes', return_value=frame
        ):
            with self.assertRaisesRegex(RuntimeError, 'write failed'):
                cache_crashes(directory)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_cached_notebook_cells_execute_offline(self):
        root = Path(__file__).resolve().parents[1]
        notebook = json.loads((root / 'COMP_333_Project_phase_1.ipynb').read_text(encoding='utf-8'))
        env = {'display': lambda value: None}
        exec(''.join(notebook['cells'][1]['source']), env)
        crashes_frame = pd.DataFrame({'crash_id': [1]})
        roads_frame = gpd.GeoDataFrame(
            {'OBJECTID': [1]}, geometry=[LineString([(0, 0), (1, 1)])], crs='EPSG:4326'
        )
        try:
            with TemporaryDirectory() as directory, patch(
                'crashes_severity.downloads.crashes.download_crashes', return_value=crashes_frame
            ), patch(
                'crashes_severity.downloads.roadways.download_roadways', return_value=roads_frame
            ):
                env['cache_crashes'] = lambda: cache_crashes(Path(directory) / 'crashes')
                env['cache_roadways'] = lambda: cache_roadways(Path(directory) / 'roads')
                for cell in notebook['cells']:
                    source = ''.join(cell['source'])
                    if cell['cell_type'] == 'code' and (
                        source.startswith('crashes_file =') or source.startswith('roads_file =')
                        or source.strip() in ('crashes.shape', 'crashes.columns', 'roads.shape', 'roads.columns')
                    ):
                        exec(source, env)
                self.assertEqual(env['crashes'].count('*').fetchone()[0], 1)
                self.assertEqual(env['roads'].count('*').fetchone()[0], 1)
        finally:
            env['connection'].close()


if __name__ == '__main__':
    unittest.main()
