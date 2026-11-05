# COMP333 Crash Severity Prediction

Phase-one data acquisition, exploration and integration for crash severity research.

## Structure

```text
COMP_333_Project_phase_1.ipynb    Run collection, exploration and integration
FD_detection.ipynb               Functional dependency checks on the raw caches (Phase 1, part C)
crashes_severity/
    config.py                   URLs, date ranges, limits and storage defaults
    downloads/
        crashes.py              Crash downloads, Parquet caching and lazy reads
        weather.py              Station discovery and date-aware weather caching
        roadways.py              Verified downloads and GeoParquet caching
    processing.py               Batch-level weather transformations
    integration/                Road/weather matching, validation and output
docs/                           Integration details and Phase 1 examples
tests/                          Offline regression checks
project_statistics/             Local dataset statistics and reports
data/raw/                       Downloaded caches (ignored by Git)
data/integrated/                Integrated dataset and reports (ignored by Git)
requirements.txt                Runtime and notebook dependencies
```

Reusable code lives in `crashes_severity/`; downloaded files live in `data/`.
The notebook coordinates execution and display. Modules do not download data on import.

## Run

Use the project Python environment and install the pinned dependencies in
`requirements.txt`. The original workflow targets Python 3.12. From the repository root:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m jupyterlab
```

Open `COMP_333_Project_phase_1.ipynb` and run all cells in order. Downloads require internet access. Restart the kernel after code or configuration changes. For Colab, clone the repository, change to its root and install the requirements first.

Defaults collect **2025 crashes** with a **1,000,000-row ceiling** and NOAA
**GHCN-hourly** weather for **`[2025-01-01, 2026-01-02)` UTC**. The exclusive end
date includes the UTC observations needed for late December 31 NYC crashes.

| Dataset | Local folder | Notebook variable |
| --- | --- | --- |
| Crashes | `data/raw/crashes/` | `crashes` |
| Weather | `data/raw/nyc_weather/` | `weather` |
| Roadways | `data/raw/roadways/` | `roads` |
| Borough boundaries | `data/raw/boroughs/` | Used by station discovery |

Caches are reused on later runs. Crash filenames depend on the URL, dates and
row limit; roadway filenames depend on the source, bounding box and fields.
Use `refresh=True` with `cache_crashes()` or `cache_roadways()` to fetch updates.
Weather filenames include the requested per-year UTC window, so outdated ranges
are not silently reused. Legacy unkeyed weather files are preserved but excluded
from automatic selection. Missing station-years are skipped; other weather
collection errors stop integration and must be retried.

Roadways use [NYS DOT Roadway Inventory Layer 6](https://gis.dot.ny.gov/hostingny/rest/services/Roadways/RoadwayDataViewer/FeatureServer/6).
Downloads verify all requested IDs and reject incomplete responses. GeoParquet
preserves geometry and EPSG:4326; do not use old Layer 3 caches for integration.
The crash downloader reads the source `collision_id` as text and renames it to
`crash_id`. Integration preserves text IDs and converts legacy numeric IDs to
text, rejecting missing, blank or duplicate IDs. Existing caches can be reused.

The notebook uses DuckDB relations for exploration: `.limit(5).df()` previews
rows and `.columns` lists fields. Calling `.df()` without a limit loads the full
result into memory. Use `geopandas.read_parquet(roads_file)` for spatial work.
Keep the shared connection open until the cleanup cell; integration reads the
saved caches independently.

## Integration

The final notebook cell calls `run_pipeline()` using the collected cache paths.
It links crashes to roads using distance and street names, and to weather using
station location and UTC observation time. A **2,000-crash sample** is validated
before the full run. Unmatched crashes are retained.

The same pipeline can run from the terminal on any branch:

```sh
python -m crashes_severity.integration --crashes data/raw/crashes/crashes_66dc793040656e22.parquet
```

Replace the filename if needed. Add `--sample-only` to print sample validation
without writing files. Use `--roads` when multiple roadway caches exist;
`--help` lists the remaining options.

Full runs save only `collisions_2025.parquet`, `validation.json` and `manifest.json`
in `data/integrated/`. New outputs are generated and validated before replacing
existing files. Raw and integrated data are excluded from Git and must be
collected or shared separately. Injury/death counts are target/audit fields,
not model predictors.

See [integration details and results](docs/data_integration.md) and
[real Phase 1 examples](docs/integration_examples.md).

## Verify

```sh
python -m unittest discover -s tests -v
```

Tests use synthetic data, mocked HTTP and temporary files; they do not download
the datasets. For local file, row, column and storage statistics, run
`python project_statistics/collect_statistics.py`. See
[project_statistics/README.md](project_statistics/README.md) for report definitions.
