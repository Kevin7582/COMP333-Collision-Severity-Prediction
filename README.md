# COMP333 Crash Severity Prediction

Phase-one data acquisition and exploration for crash severity research.

## Structure

```text
COMP_333_Project_phase_1.ipynb    Run the workflow and inspect datasets
crashes_severity/
    config.py                   URLs, date ranges, limits, and storage defaults
    data/
        crashes.py              Paginated NYC crash downloads
        weather.py              Station discovery, weather caching, lazy reads
        roadways.py              Verified NYC roadway downloads by record ID
    processing.py               Batch-level weather transformations
tests/                          Offline regression checks
data/raw/nyc_weather/           Generated weather cache (ignored by Git)
requirements.txt                Runtime and notebook dependencies
```

The notebook owns execution order, timing, and display. Modules expose reusable
functions and do not download data on import. Training and evaluation can be
added as separate modules when those phases are implemented.

## Run

From the repository root:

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

Roadway downloads first query every matching record ID, then retrieve those
records in batches. Progress shows downloaded versus expected records. Every
batch is checked for missing or duplicate IDs, and transient HTTP failures are
retried. An incomplete download raises an error instead of returning partial
results. Rerun the roadway cell after a failure; restart the kernel after code
changes so the notebook imports the updated downloader.

## Verify

```powershell
python -m unittest discover -s tests -v
```

These checks use mocked HTTP responses and temporary Parquet files; they do not
download the full datasets.

Crash downloads expose the record identifier as `crash_id`. The source API's
required `collision_id` field name is used only for querying and reading the
response, then renamed for use throughout the project.
