# Project statistics

Run from the project root with the existing project dependencies installed:

```powershell
python project_statistics/collect_statistics.py
```

The script scans `data/raw/` and prints a summary. It reads Parquet metadata,
without downloading data or loading full tables into memory. Its default paths
also work when launched from another working directory.

Reports are regenerated in `project_statistics/reports/`:

- `dataset_summary.md`: readable table for your project report.
- `dataset_summary.csv`: summary for spreadsheet software.
- `dataset_details.json`: full column names and types, per-file row counts and
  sizes, exact total sizes in bytes, and counting definitions.

The borough boundaries used for weather station discovery are cached as
GeoParquet in `data/raw/boroughs/` and appear as their own `boroughs` dataset row.
Run the station discovery cell once to create this cache if it is missing.

Each dataset folder containing Parquet files counts as **one logical table**.
For example, the weather station-year files together form one weather table.
These counts do not imply that SQL tables have been created in a database.
Columns are counted using the union of exact field names within each dataset.
The total column count is the sum across datasets, including shared names.

File counts and sizes include all files, while rows and columns come only from
Parquet files (including GeoParquet). MB means 1,000,000 bytes.

Two size measurements are reported:

- **Disk size (MB)**: actual local file sizes, including compression and metadata.
- **Uncompressed Parquet (MB)**: sum of uncompressed column-chunk sizes recorded
  in the Parquet footers. The script only reads metadata; it does not decompress
  or load observations. This excludes file footers, other file overhead, and
  non-Parquet files. Parquet encodings such as dictionaries still apply, so this
  is not the size of raw CSV text or a DataFrame in RAM. Those representations
  have different sizes that cannot be determined exactly from this metadata.

Rows are stored observations, without deduplication. If multiple cache versions
exist in a dataset folder, all versions are counted; this is a storage inventory.
Only downloaded local files are measured, not the full remote source datasets.

Optional custom locations:

```powershell
python project_statistics/collect_statistics.py --data-dir data/raw --output-dir project_statistics/reports
```
