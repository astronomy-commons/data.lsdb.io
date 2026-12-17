from __future__ import annotations

import argparse
import os
from pathlib import Path

from hats.catalog.catalog_collection import CatalogCollection
from hats.catalog.index.index_catalog import IndexCatalog
from hats.catalog.margin_cache.margin_catalog import MarginCatalog
from hats.io.summary_file import write_catalog_summary_file, write_partition_info_png, write_skymap_png
from hats.loaders import read_hats

DEFAULT_BASE_URI = "https://data.lsdb.io/hats"
DEFAULT_PUBLISHED_ROOT = "/astro/store/shire/hats/catalogs/published"


def _sub_catalog_paths(collection: CatalogCollection) -> list[Path]:
    paths = [collection.main_catalog_dir]
    if collection.all_margins is not None:
        for margin_name in collection.all_margins:
            paths.append(collection.collection_path / margin_name)
    if collection.all_indexes is not None:
        for index_path in collection.all_indexes.values():
            paths.append(collection.collection_path / index_path)
    return paths


def process_path(catalog_path: str, base_uri: str, published_root: Path) -> None:
    try:
        rel = Path(os.path.abspath(catalog_path)).relative_to(published_root)
    except ValueError:
        print(f"[skip] {catalog_path}: not under {published_root}, so not served")
        return
    catalog = read_hats(catalog_path)
    catalog_uri = f"{base_uri}/{rel.as_posix()}"
    write_catalog_summary_file(catalog_path, fmt="markdown", uri=catalog_uri)
    write_catalog_summary_file(catalog_path, fmt="html", uri=catalog_uri)

    if not isinstance(catalog, MarginCatalog) and not isinstance(catalog, IndexCatalog):
        write_skymap_png(catalog_path)
        write_partition_info_png(catalog_path)
    print(f"[done] {catalog_path}")

    if isinstance(catalog, CatalogCollection):
        write_skymap_png(catalog.main_catalog_dir)
        write_partition_info_png(catalog.main_catalog_dir)
        print(f"[done] {catalog.main_catalog_dir} (pngs)")
        for sub_path in _sub_catalog_paths(catalog):
            try:
                sub_uri = f"{catalog_uri}/{Path(sub_path).name}"
                write_catalog_summary_file(sub_path, fmt="markdown", uri=sub_uri)
                write_catalog_summary_file(sub_path, fmt="html", uri=sub_uri)
                print(f"[done]   {sub_path}")
            except Exception as e:
                print(f"[error]  {sub_path}: {e}")


def main():
    parser = argparse.ArgumentParser(description="Generate summary files and images for HATS catalogs.")
    parser.add_argument(
        "paths_file",
        help="Text file with one catalog path per line; each path must be under --published-root",
    )
    parser.add_argument(
        "--base-uri",
        default=DEFAULT_BASE_URI,
        help=f"Public base URI the catalogs are served from (default: {DEFAULT_BASE_URI})",
    )
    parser.add_argument(
        "--published-root",
        default=DEFAULT_PUBLISHED_ROOT,
        help=f"Directory whose symlinks data.lsdb.io serves (default: {DEFAULT_PUBLISHED_ROOT})",
    )
    args = parser.parse_args()
    base_uri = args.base_uri.rstrip("/")
    published_root = Path(os.path.abspath(args.published_root))
    with open(args.paths_file) as f:
        for line in f:
            path = line.strip()
            if path != "":
                try:
                    process_path(path, base_uri, published_root)
                except Exception as e:
                    print(f"[error] {path}: {e}")


if __name__ == "__main__":
    main()
