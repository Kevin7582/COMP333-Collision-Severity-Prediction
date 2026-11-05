"""Verify borough boundary caching and its dataset summary row offline."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import geopandas as gpd
from shapely.geometry import box, mapping

from crashes_severity.downloads.boroughs import cache_boroughs
from project_statistics.collect_statistics import collect_statistics, write_reports


class BoroughDatasetStatisticsTests(unittest.TestCase):
    def test_boundary_cache_reuse_and_statistics(self):
        client = Mock()
        client.get.return_value.json.return_value = {"features": [
            {"geometry": mapping(box(-74, 40, -73, 41)),
             "properties": {"boroname": "Queens", "borocode": "4"}}
        ]}
        with TemporaryDirectory() as directory:
            root = Path(directory) / "raw"
            path = cache_boroughs(root / "boroughs", session=client)
            self.assertEqual(cache_boroughs(root / "boroughs", session=client), path)
            client.get.assert_called_once()
            frame = gpd.read_parquet(path)
            self.assertEqual(frame.crs.to_epsg(), 4326)
            self.assertEqual(frame.boroname.tolist(), ["Queens"])
            self.assertTrue(frame.geometry.iloc[0].equals(box(-74, 40, -73, 41)))
            report = collect_statistics(root)
            item = report["datasets"][0]
            self.assertEqual(item["dataset"], "boroughs")
            for field, expected in {"files": 1, "parquet_files": 1, "tables": 1,
                                    "rows": 1, "columns": 3}.items():
                self.assertEqual(item[field], expected)
            self.assertEqual(item["size_bytes"], path.stat().st_size)
            self.assertGreater(item["uncompressed_parquet_bytes"], 0)
            self.assertIn("| boroughs | 1 | 1 | 1 | 1 | 3 |", write_reports(report, Path(directory) / "reports"))
            original = path.read_bytes()
            client.get.side_effect = RuntimeError("download failed")
            with self.assertRaisesRegex(RuntimeError, "download failed"):
                cache_boroughs(root / "boroughs", session=client, refresh=True)
            self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
