"""Run with python -m crashes_severity.integration --help."""

import argparse
import json
from pathlib import Path

from crashes_severity import config as source_config
from crashes_severity.downloads.weather import cached_weather_files
from .pipeline import run_pipeline
from .schema import IntegrationConfig

ROOT = Path(__file__).resolve().parents[2]


def single_cache(directory, label):
    paths = sorted(directory.glob("*.parquet"))
    if len(paths) != 1:
        raise ValueError(f"Expected one {label} cache in {directory}; found {len(paths)}. Pass --{label} explicitly.")
    return paths[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crashes", type=Path, help="Explicit crash cache (required when multiple caches exist)")
    parser.add_argument("--roads", type=Path, help="Explicit roadway GeoParquet cache")
    parser.add_argument("--weather", type=Path, nargs="+", help="GHCN-hourly files, including any UTC buffer")
    parser.add_argument("--station-metadata", type=Path, help="Optional local CSV: station_id,latitude,longitude")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data/integrated")
    parser.add_argument("--config", type=Path, help="JSON overrides for IntegrationConfig fields")
    parser.add_argument("--sample-only", action="store_true", help="Validate sample and print results without writing files")
    args = parser.parse_args()
    try:
        config = IntegrationConfig(**json.loads(args.config.read_text())) if args.config else IntegrationConfig()
        run_pipeline(
            args.crashes or single_cache(ROOT / "data/raw/crashes", "crashes"),
            args.roads or single_cache(ROOT / "data/raw/roadways", "roads"),
            args.weather or cached_weather_files(ROOT / source_config.WEATHER_OUTPUT_DIR),
            output_dir=args.output_dir, config=config, sample_only=args.sample_only,
            station_metadata_file=args.station_metadata,
        )
    except (ValueError, FileNotFoundError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
