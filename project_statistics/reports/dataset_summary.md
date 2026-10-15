# Local dataset statistics

Generated (UTC): 2026-10-15T20:23:57.895986+00:00

| Dataset | Files | Parquet files | Logical tables | Rows | Columns | Disk size (MB) | Uncompressed Parquet (MB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| crashes | 1 | 1 | 1 | 50,000 | 29 | 1.039 | 1.356 |
| nyc_weather | 81 | 81 | 1 | 951,509 | 332 | 74.118 | 137.207 |
| roadways | 1 | 1 | 1 | 35,300 | 61 | 9.180 | 10.345 |
| TOTAL | 83 | 83 | 3 | 1,036,809 | 422 | 84.337 | 148.908 |

- **tables**: One logical table per folder containing Parquet files; no persistent SQL tables are counted.
- **rows**: Sum of stored Parquet rows, including any duplicates or overlapping cache versions.
- **columns**: Union of exact Parquet field names per dataset; TOTAL sums dataset column counts, not globally unique names.
- **size_mb**: All local file sizes in decimal MB (1 MB = 1,000,000 bytes); compressed on-disk size, not RAM usage.
- **uncompressed_parquet_mb**: Sum of Parquet column-chunk uncompressed sizes from footer metadata, in decimal MB. Excludes file footer/other file overhead and non-Parquet files. Parquet encodings (e.g. dictionaries) remain; this is not raw CSV size or in-memory DataFrame size. No data is decompressed.
- **other_files**: Non-Parquet files contribute only to file counts and size.
