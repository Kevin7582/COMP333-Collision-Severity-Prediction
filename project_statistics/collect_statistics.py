"""Report local dataset statistics without downloading or loading full tables."""

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.parquet as pq


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SUMMARY_FIELDS = [
    "dataset", "files", "parquet_files", "tables", "rows", "columns",
    "size_bytes", "size_mb", "uncompressed_parquet_bytes", "uncompressed_parquet_mb",
]


def collect_statistics(data_root):
    """Treat each immediate dataset folder as one logical Parquet table.

    Rows are summed across files, not deduplicated. Columns are the union of
    exact field names across files. All files contribute to file count and size;
    only Parquet files contribute to table, row, and column counts.
    """
    data_root = Path(data_root)
    if not data_root.is_dir():
        raise ValueError(f"Data directory does not exist: {data_root}")
    folders = sorted(path for path in data_root.iterdir() if path.is_dir())
    # Also include files stored directly in the data root, if present.
    groups = [(path.name, sorted(p for p in path.rglob("*") if p.is_file()))
              for path in folders]
    root_files = sorted(p for p in data_root.iterdir() if p.is_file())
    if root_files:
        groups.append(("(root files)", root_files))

    datasets = []
    for name, files in groups:
        if not files:
            continue
        file_details = []
        columns = {}
        rows = 0
        parquet_count = 0
        for path in files:
            detail = {
                "path": path.relative_to(data_root).as_posix(),
                "size_bytes": path.stat().st_size,
            }
            if path.suffix.lower() == ".parquet":
                try:
                    with pq.ParquetFile(path) as parquet:
                        detail["rows"] = parquet.metadata.num_rows
                        detail["columns"] = len(parquet.schema_arrow)
                        # Footer metadata only: never read or decompress data pages.
                        detail["uncompressed_parquet_bytes"] = sum(
                            parquet.metadata.row_group(group).column(column).total_uncompressed_size
                            for group in range(parquet.metadata.num_row_groups)
                            for column in range(parquet.metadata.num_columns)
                        )
                        for field in parquet.schema_arrow:
                            columns.setdefault(field.name, set()).add(str(field.type))
                except Exception as error:
                    raise ValueError(f"Cannot inspect Parquet file {path}: {error}") from error
                rows += detail["rows"]
                parquet_count += 1
            file_details.append(detail)
        size = sum(item["size_bytes"] for item in file_details)
        uncompressed = sum(item.get("uncompressed_parquet_bytes", 0) for item in file_details)
        datasets.append({
            "dataset": name,
            "files": len(files),
            "parquet_files": parquet_count,
            "tables": int(parquet_count > 0),
            "rows": rows,
            "columns": len(columns),
            "size_bytes": size,
            "size_mb": size / 1_000_000,
            "uncompressed_parquet_bytes": uncompressed,
            "uncompressed_parquet_mb": uncompressed / 1_000_000,
            "column_details": [
                {"name": name, "types": sorted(types)}
                for name, types in columns.items()
            ],
            "file_details": file_details,
        })
    if not datasets:
        raise ValueError(f"No dataset files found in {data_root}")
    totals = {field: sum(dataset[field] for dataset in datasets)
              for field in SUMMARY_FIELDS if field not in ("dataset", "size_mb", "uncompressed_parquet_mb")}
    totals.update(dataset="TOTAL", size_mb=totals["size_bytes"] / 1_000_000,
                  uncompressed_parquet_mb=totals["uncompressed_parquet_bytes"] / 1_000_000)
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "data_root": str(data_root.resolve()),
        "definitions": {
            "tables": "One logical table per folder containing Parquet files; no persistent SQL tables are counted.",
            "rows": "Sum of stored Parquet rows, including any duplicates or overlapping cache versions.",
            "columns": "Union of exact Parquet field names per dataset; TOTAL sums dataset column counts, not globally unique names.",
            "size_mb": "All local file sizes in decimal MB (1 MB = 1,000,000 bytes); compressed on-disk size, not RAM usage.",
            "uncompressed_parquet_mb": "Sum of Parquet column-chunk uncompressed sizes from footer metadata, in decimal MB. Excludes file footer/other file overhead and non-Parquet files. Parquet encodings (e.g. dictionaries) remain; this is not raw CSV size or in-memory DataFrame size. No data is decompressed.",
            "other_files": "Non-Parquet files contribute only to file counts and size.",
        },
        "datasets": datasets,
        "totals": totals,
    }


def write_reports(report, output_dir):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    records = [*report["datasets"], report["totals"]]
    with (output_dir / "dataset_summary.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for record in records:
            writer.writerow({**record, "size_mb": f"{record['size_mb']:.6f}",
                             "uncompressed_parquet_mb": f"{record['uncompressed_parquet_mb']:.6f}"})
    (output_dir / "dataset_details.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    lines = [
        "# Local dataset statistics", "",
        f"Generated (UTC): {report['generated_at_utc']}", "",
        "| Dataset | Files | Parquet files | Logical tables | Rows | Columns | Disk size (MB) | Uncompressed Parquet (MB) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for record in records:
        lines.append(
            f"| {record['dataset']} | {record['files']:,} | {record['parquet_files']:,} "
            f"| {record['tables']:,} | {record['rows']:,} | {record['columns']:,} "
            f"| {record['size_mb']:.3f} | {record['uncompressed_parquet_mb']:.3f} |"
        )
    lines += ["", *[f"- **{key}**: {value}" for key, value in report["definitions"].items()], ""]
    markdown = "\n".join(lines)
    (output_dir / "dataset_summary.md").write_text(markdown, encoding="utf-8")
    return markdown


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=PROJECT_ROOT / "data" / "raw",
                        help="Root containing the dataset folders (default: project data/raw).")
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent / "reports",
                        help="Where to save Markdown, CSV, and JSON reports.")
    args = parser.parse_args()
    try:
        report = collect_statistics(args.data_dir)
    except ValueError as error:
        parser.exit(1, f"Error: {error}\n")
    print(write_reports(report, args.output_dir))
    print(f"Reports saved to: {args.output_dir.resolve()}")


if __name__ == "__main__":
    main()
