# COMP333 Crash Severity Prediction

Phase-one data acquisition and exploration for crash severity research.

## Structure

```text
COMP_333_Project_phase_1.ipynb    Run the workflow and inspect datasets
crashes_severity/
    config.py                   URLs, date ranges, limits, and storage defaults
    downloads/
        crashes.py              Crash downloads, Parquet caching, lazy reads
        weather.py              Station discovery, weather caching, lazy reads
        roadways.py              Verified downloads, GeoParquet caching, lazy reads
    processing.py               Batch-level weather transformations
tests/                          Offline regression checks
data/raw/                       Generated dataset caches (ignored by Git)
requirements.txt                Runtime and notebook dependencies
```

`crashes_severity/downloads/` contains Python code that retrieves and caches
datasets. The top-level `data/` folder contains the downloaded files themselves.

The notebook owns execution order, timing, and display. Modules expose reusable
functions and do not download data on import. Training and evaluation can be
added as separate modules when those phases are implemented.

## Run

Use Python 3.12 (the data workflow is tested on Python 3.12.7). Direct
dependencies are pinned in `requirements.txt` so collaborators install the same
versions. From the repository root:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m jupyterlab
```

Open `COMP_333_Project_phase_1.ipynb` and run the cells in order. Downloads require
internet access and may take several minutes. For Colab, clone the repository,
change the working directory to its root, then install `requirements.txt` before
running the notebook.

Defaults preserve the notebook's crash limit of 50,000 and original date
ranges. Crash and weather ranges differ; align them explicitly before a
future join. Weather uses an exclusive end date. Cached weather now lives under
`data/raw/nyc_weather/` rather than the Colab-specific `/content/nyc_weather`.
Use a separate cache directory when changing dates because saved files have
already been filtered. Missing station-years are skipped, and download failures
are returned for inspection and retry.

Weather processing removes duplicates within each batch, matching the original
notebook. It does not deduplicate across batches or retain the entire dataset in
memory. Keep the DuckDB connection open while using its weather relation; the
notebook closes it at the end.

Crashes and roadways are also saved locally and read through DuckDB:

| Dataset | Local folder | Notebook variable |
| --- | --- | --- |
| Crashes | `data/raw/crashes/` | `crashes` |
| Weather | `data/raw/nyc_weather/` | `weather` |
| Roadways | `data/raw/roadways/` | `roads` |

The notebook calls `cache_crashes()` and `cache_roadways()`, which download on
the first run and reuse local files on later runs. Cache filenames include a
short identifier derived from the download settings, so different crash dates
or limits and different roadway selections do not reuse the wrong file. Pass
`refresh=True` to either cache function to fetch updated source data.

The original `download_crashes()` and `download_roadways()` functions still
return Pandas and GeoPandas frames. Initial downloads still use those functions
and hold the downloaded dataset in memory before saving. Subsequent exploration
reads the saved files lazily through DuckDB. The notebook's `crashes` and `roads`
variables are now DuckDB relations: use `.limit(5).df()` for a small preview,
`.columns` for column names, and `.filter(...)` to select rows. Calling `.df()`
without a limit loads the full selected result into memory.

Roadways are saved as GeoParquet, preserving geometry and EPSG:4326 metadata.
The source is [NYSDOT Roadway Inventory, layer 6](https://gis.dot.ny.gov/hostingny/rest/services/Roadways/RoadwayDataViewer/FeatureServer/6).
All source attributes are retained, using the existing NYC bounding box.
Earlier layer 3 cache files belong to a different service and must not be used
for layer 6 analysis or included in its statistics. Superseded local files can
be kept under `data/archive/` outside the statistics script's `data/raw/` scan.
For maps or spatial operations with GeoPandas, use
`geopandas.read_parquet(roads_file)` to load the cached roads as a GeoDataFrame.
Keep the notebook's shared DuckDB connection open while using any relation;
the final cell closes it.

Roadway downloads first query every matching record ID, then retrieve those
records in batches. Progress shows downloaded versus expected records. Every
batch is checked for missing or duplicate IDs, and transient HTTP failures are
retried. An incomplete download raises an error instead of returning partial
results. Rerun the roadway cell after a failure; restart the kernel after code
changes so the notebook imports the updated downloader.

## Verify

To collect local dataset file counts, logical table counts, row and column
counts, and storage sizes, run `python project_statistics/collect_statistics.py`.
See [project_statistics/README.md](project_statistics/README.md) for counting
definitions and the generated Markdown, CSV, and JSON reports.

```powershell
python -m unittest discover -s tests -v
```

These checks use mocked HTTP responses and temporary Parquet files; they do not
download the full datasets.

Crash downloads expose the record identifier as `crash_id`. The source API's
required `collision_id` field name is used only for querying and reading the
response, then renamed for use throughout the project.
