#!/usr/bin/env python
"""prep_visits.py — Roman prompt L4 source catalogs: one Parquet file per visit, footer metadata as columns.

The archive publishes one small file per visit x skycell x filter (30 to ~1,100 rows). Visit, skycell, filter and
observation time are in the Parquet footer (`roman.meta.*` keys), not in columns. This step reads the files named in
a fixed list (never a directory glob: the raw directory may still be filling), appends the footer values as columns,
and writes one file per visit. hats-import then reads those files (same pattern as the hats-publish step 2a).

Every footer value is checked against the file name; any disagreement stops the run with the file named.

Schemas differ between files (reprocessed visits carry extra columns in another order; empty catalogs have fewer
columns). A first pass reads every footer and builds one target schema: the columns of the most common variant in its
order, then the columns that only other variants have. A column a file lacks is written as null; a column with two
different types stops the run. Files with zero rows are skipped (counted in the manifest and the summary) and do not
contribute columns.

    prep_visits.py --raw DIR --list snapshot_files.txt --out DIR [--workers 16]

Writes: <out>/<program>_p_<visit>_cat.parquet, <out>/_prep_manifest.tsv (one line per raw file),
<out>/_prep_summary.json, <out>/_column_descriptions_variant<i>.yaml (the `table_meta_yaml` footer value of one
file per schema variant that has rows).
"""
import argparse
import json
import os
import re
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

import numpy as np  # first: the pip pyarrow wheel loads the system libstdc++ when it is the first C++ import
import pyarrow as pa
import pyarrow.parquet as pq
from astropy.time import Time

NAME = re.compile(r"^(?P<prog>r\d{5})_p_(?P<visit>v\d{14})_(?P<skycell>[0-9a-z]+)_(?P<filt>f\d{3})_cat\.parquet$")

# column name -> (footer key, arrow type). Times are ISO strings in the footer; stored as MJD (UTC assumed).
ADDED = [
    ("program", "roman.meta.observation.program", pa.int32()),
    ("visit", "roman.meta.observation.exposure_grouping", pa.string()),
    ("skycell", "roman.meta.wcsinfo.skycell_name", pa.string()),
    ("filter", "roman.meta.instrument.optical_element", pa.string()),
    ("mjd_first", "roman.meta.coadd_info.time_first", pa.float64()),
    ("mjd_mean", "roman.meta.coadd_info.time_mean", pa.float64()),
    ("mjd_last", "roman.meta.coadd_info.time_last", pa.float64()),
    ("exposure_time", "roman.meta.coadd_info.exposure_time", pa.float64()),
    ("file_date", "roman.meta.file_date", pa.string()),
    ("cal_version", "roman.meta.calibration_software_version", pa.string()),
]


def bare_schema(schema: pa.Schema) -> pa.Schema:
    return pa.schema([pa.field(f.name, f.type) for f in schema])


def footer_values(path: str, name: str, meta: dict) -> dict:
    m = NAME.match(name)
    if not m:
        raise ValueError(f"{name}: file name does not match the expected pattern")
    raw = {}
    for col, key, _ in ADDED:
        if key.encode() not in meta:
            raise ValueError(f"{name}: footer key {key} is missing")
        raw[col] = meta[key.encode()].decode()
    out = {
        "program": int(raw["program"]),
        "visit": raw["visit"],
        "skycell": raw["skycell"],
        "filter": raw["filter"],
        "exposure_time": float(raw["exposure_time"]),
        "file_date": raw["file_date"],
        "cal_version": raw["cal_version"],
    }
    for col in ("mjd_first", "mjd_mean", "mjd_last"):
        out[col] = float(Time(raw[col], format="isot", scale="utc").mjd)
    checks = [
        (f"r{out['program']:05d}", m["prog"], "program"),
        (out["visit"], m["visit"], "visit"),
        (out["skycell"], m["skycell"], "skycell"),
        (out["filter"].lower(), m["filt"], "filter"),
        (meta.get(b"roman.meta.filename", b"").decode(), name, "roman.meta.filename"),
    ]
    for got, want, what in checks:
        if got != want:
            raise ValueError(f"{name}: footer {what} = {got!r} disagrees with the file name ({want!r})")
    return out


def scan(job):
    """Footer only: (name, ((column, type), ...), rows)."""
    raw_dir, name = job
    f = pq.ParquetFile(os.path.join(raw_dir, name))
    return name, tuple((x.name, str(x.type)) for x in f.schema_arrow), f.metadata.num_rows


def do_visit(job):
    raw_dir, out_path, names, ref_schema_bytes, variant_of = job
    ref = pa.ipc.read_schema(pa.py_buffer(ref_schema_bytes))
    tables, lines = [], []
    for name in names:
        path = os.path.join(raw_dir, name)
        f = pq.ParquetFile(path)
        vals = footer_values(path, name, f.schema_arrow.metadata or {})
        n = f.metadata.num_rows
        out_name = os.path.basename(out_path) if n else "-"
        lines.append((name, n, os.path.getsize(path), f.metadata.num_row_groups, vals["visit"], vals["mjd_mean"],
                      vals["file_date"], vals["cal_version"], variant_of[name], len(f.schema_arrow), out_name))
        if n == 0:
            continue
        table = f.read()
        if table.num_rows != n:
            raise ValueError(f"{name}: read {table.num_rows} rows, footer says {n}")
        extra = set(table.column_names) - set(ref.names)
        if extra:
            raise ValueError(f"{name}: columns not in the target schema: {sorted(extra)}")
        cols = []
        for field in ref:
            if field.name in table.column_names:
                col = table.column(field.name)
                if col.type != field.type:
                    raise ValueError(f"{name}: column {field.name} is {col.type}, target is {field.type}")
            else:
                col = pa.nulls(n, type=field.type)
            cols.append(col)
        table = pa.table(cols, schema=ref)
        for col, _, typ in ADDED:
            table = table.append_column(pa.field(col, typ), pa.array([vals[col]] * n, type=typ))
        tables.append(table)
    if not tables:
        return lines
    merged = pa.concat_tables(tables)
    tmp = out_path + ".tmp"
    pq.write_table(merged, tmp, compression="zstd", compression_level=3)
    os.replace(tmp, out_path)
    return lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", required=True)
    ap.add_argument("--list", required=True, help="file names (one per line) to read from --raw")
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=16)
    a = ap.parse_args()
    os.umask(0o002)
    os.makedirs(a.out, exist_ok=True)

    names = sorted(x.strip() for x in open(a.list) if x.strip())
    bad = [n for n in names if not NAME.match(n)]
    if bad:
        print(f"{len(bad)} names do not match the pattern, e.g. {bad[:3]}", file=sys.stderr)
        return 2
    by_visit = defaultdict(list)
    for n in names:
        m = NAME.match(n)
        by_visit[(m["prog"], m["visit"])].append(n)

    # pass 1: footers -> schema variants -> one target schema
    variants, rows_of = defaultdict(list), {}
    with ProcessPoolExecutor(max_workers=a.workers) as pool:
        for name, sig, rows in pool.map(scan, [(a.raw, n) for n in names], chunksize=200):
            rows_of[name] = rows
            variants[sig].append(name)
    filled = sorted((s for s in variants if any(rows_of[n] for n in variants[s])),
                    key=lambda s: -sum(1 for n in variants[s] if rows_of[n]))
    order = filled + [s for s in variants if s not in filled]
    variant_of = {n: i for i, s in enumerate(order) for n in variants[s]}
    target, types = [], {}
    for sig in filled:
        for col, typ in sig:
            if col not in types:
                types[col] = typ
                target.append(col)
            elif types[col] != typ:
                print(f"column {col}: {types[col]} and {typ} in different files, e.g. {variants[sig][0]}", file=sys.stderr)
                return 2
    arrow_types = {}
    for sig in filled:
        schema = pq.ParquetFile(os.path.join(a.raw, variants[sig][0])).schema_arrow
        for f in schema:
            arrow_types.setdefault(f.name, f.type)
    ref = pa.schema([pa.field(c, arrow_types[c]) for c in target])
    clash = [c for c, _, _ in ADDED if c in ref.names]
    if clash:
        print(f"added column names already exist in the source: {clash}", file=sys.stderr)
        return 2
    variant_info = []
    for i, sig in enumerate(order):
        cols = [c for c, _ in sig]
        variant_info.append({
            "variant": i, "files": len(variants[sig]), "rows": int(sum(rows_of[n] for n in variants[sig])),
            "columns": len(sig), "example": variants[sig][0],
            "missing_from_target": [c for c in target if c not in cols],
            "not_in_target": [c for c in cols if c not in target]})
        print(json.dumps(variant_info[-1]), flush=True)
    for i, sig in enumerate(filled):
        yaml_text = (pq.ParquetFile(os.path.join(a.raw, variants[sig][0])).schema_arrow.metadata or {}).get(b"table_meta_yaml", b"").decode()
        with open(os.path.join(a.out, f"_column_descriptions_variant{i}.yaml"), "w") as fh:
            fh.write(yaml_text)
    ref_bytes = ref.serialize().to_pybytes()

    jobs = [(a.raw, os.path.join(a.out, f"{prog}_p_{visit}_cat.parquet"), files, ref_bytes,
             {n: variant_of[n] for n in files})
            for (prog, visit), files in sorted(by_visit.items())]
    lines, done = [], 0
    with ProcessPoolExecutor(max_workers=a.workers) as pool:
        for res in pool.map(do_visit, jobs):
            lines.extend(res)
            done += 1
            if done % 25 == 0 or done == len(jobs):
                print(f"{done}/{len(jobs)} visits, {len(lines)} files, {sum(x[1] for x in lines)} rows", flush=True)

    with open(os.path.join(a.out, "_prep_manifest.tsv"), "w") as fh:
        fh.write("raw_file\trows\traw_bytes\trow_groups\tvisit\tmjd_mean\tfile_date\tcal_version\tschema_variant\tsource_columns\tout_file\n")
        for x in lines:
            fh.write("\t".join(str(v) for v in x) + "\n")
    rows = np.array([x[1] for x in lines])
    mjd = np.array([x[5] for x in lines])
    summary = {
        "raw_files": len(lines), "visits": len(jobs), "rows": int(rows.sum()),
        "out_files": len({x[10] for x in lines if x[10] != "-"}),
        "rows_per_file": {"min": int(rows.min()), "median": float(np.median(rows)), "max": int(rows.max())},
        "empty_files": int((rows == 0).sum()),
        "raw_bytes": int(sum(x[2] for x in lines)),
        "row_groups_max": int(max(x[3] for x in lines)),
        "mjd_min": float(mjd.min()), "mjd_max": float(mjd.max()),
        "cal_versions": sorted({x[7] for x in lines}),
        "target_source_columns": len(ref), "added_columns": [c for c, _, _ in ADDED],
        "schema_variants": variant_info,
    }
    with open(os.path.join(a.out, "_prep_summary.json"), "w") as fh:
        json.dump(summary, fh, indent=1)
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
