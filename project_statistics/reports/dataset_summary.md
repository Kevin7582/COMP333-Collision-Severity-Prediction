# Local dataset statistics

Generated (UTC): 2026-11-05T21:36:15.091707+00:00

| Dataset | Files | Parquet files | Logical tables | Rows | Columns | Disk size (MB) | Uncompressed Parquet (MB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| boroughs | 1 | 1 | 1 | 5 | 5 | 1.250 | 1.299 |
| crashes | 2 | 2 | 1 | 135,546 | 29 | 4.541 | 6.732 |
| nyc_weather | 47 | 47 | 1 | 513,586 | 332 | 39.994 | 70.949 |
| roadways | 1 | 1 | 1 | 35,300 | 61 | 9.180 | 10.345 |
| TOTAL | 51 | 51 | 4 | 684,437 | 427 | 54.965 | 89.326 |

- **tables**: One logical table per folder containing Parquet files; no persistent SQL tables are counted.
- **rows**: Sum of stored Parquet rows, including any duplicates or overlapping cache versions.
- **columns**: Union of exact Parquet field names per dataset; TOTAL sums dataset column counts, not globally unique names.
- **size_mb**: All local file sizes in decimal MB (1 MB = 1,000,000 bytes); compressed on-disk size, not RAM usage.
- **uncompressed_parquet_mb**: Sum of Parquet column-chunk uncompressed sizes from footer metadata, in decimal MB. Excludes file footer/other file overhead and non-Parquet files. Parquet encodings (e.g. dictionaries) remain; this is not raw CSV size or in-memory DataFrame size. No data is decompressed.
- **other_files**: Non-Parquet files contribute only to file counts and size.
