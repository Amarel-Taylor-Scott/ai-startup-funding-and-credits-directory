"""Deterministic format, link, CSV safety, and manifest schema validator."""

from __future__ import annotations

import argparse
import csv
import json
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence


def _axis(grid: Dict[str, Any], key: str) -> Any:
    return grid["parameters"][key]["active"]


def _load_grid(root: Path, grid_path: Optional[str | Path] = None) -> Dict[str, Any]:
    path = Path(grid_path) if grid_path else root / "config" / "directory_grid.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _validate_url(url: Any, allowed_schemes: Sequence[str]) -> Optional[str]:
    if not isinstance(url, str) or not url.strip():
        return "empty_url"
    cleaned = url.strip()
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() not in {s.lower() for s in allowed_schemes}:
        return f"disallowed_scheme:{parsed.scheme or 'none'}"
    if not parsed.netloc:
        return "missing_host"
    if any(ch.isspace() for ch in cleaned):
        return "whitespace_in_url"
    return None


def validate_directory(
    root_dir: str | Path,
    grid: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Validate index.json, catalog.csv, server.json, and llms.txt deterministically."""
    root = Path(root_dir).resolve()
    cfg = grid or _load_grid(root)
    allowed_schemes = list(_axis(cfg, "allowed_url_schemes"))
    required_sections = list(_axis(cfg, "required_index_sections"))
    formula_prefixes = tuple(str(p) for p in _axis(cfg, "csv_formula_prefixes"))
    section_fields = {
        "official_programs": list(_axis(cfg, "required_program_fields")),
        "community_lists": list(_axis(cfg, "required_community_fields")),
        "posted_federal_grants": list(_axis(cfg, "required_grant_fields")),
    }

    errors: List[str] = []
    counts: Dict[str, int] = {}

    index_path = root / "index.json"
    if not index_path.is_file():
        errors.append("missing_file:index.json")
        index_data: Dict[str, Any] = {}
    else:
        raw_index = index_path.read_text(encoding="utf-8")
        if "\u2014" in raw_index:
            errors.append("em_dash_detected:index.json")
        index_data = json.loads(raw_index)

    for sec in required_sections:
        rows = index_data.get(sec)
        if not isinstance(rows, list):
            errors.append(f"missing_or_invalid_section:{sec}")
            counts[sec] = 0
            continue
        counts[sec] = len(rows)
        seen_urls: set[str] = set()
        req_fields = section_fields.get(sec, [])
        for idx, row in enumerate(rows):
            if not isinstance(row, dict):
                errors.append(f"non_object_row:{sec}[{idx}]")
                continue
            for field in req_fields:
                val = row.get(field)
                if val is None or (isinstance(val, str) and not val.strip()):
                    errors.append(f"missing_field:{sec}[{idx}].{field}")
            url_val = row.get("url")
            url_err = _validate_url(url_val, allowed_schemes)
            if url_err:
                errors.append(f"invalid_url:{sec}[{idx}]:{url_err}")
            else:
                norm_url = str(url_val).strip().rstrip("/")
                if norm_url in seen_urls:
                    errors.append(f"duplicate_url:{sec}:{norm_url}")
                seen_urls.add(norm_url)

    # Validate catalog.csv formula neutralization and non-empty rows
    csv_path = root / "catalog.csv"
    csv_rows_count = 0
    if not csv_path.is_file():
        errors.append("missing_file:catalog.csv")
    else:
        raw_csv = csv_path.read_text(encoding="utf-8")
        if "\u2014" in raw_csv:
            errors.append("em_dash_detected:catalog.csv")
        reader = csv.reader(raw_csv.splitlines())
        header = next(reader, None)
        if not header:
            errors.append("empty_csv:catalog.csv")
        else:
            for row_num, row in enumerate(reader, start=1):
                csv_rows_count += 1
                if len(row) != len(header):
                    errors.append(f"csv_column_mismatch:row_{row_num}")
                for col_idx, cell in enumerate(row):
                    if cell and any(cell.startswith(p) for p in formula_prefixes):
                        errors.append(f"csv_unescaped_formula:row_{row_num}:col_{col_idx}")

    # Validate server.json MCP discovery manifest
    server_path = root / "server.json"
    if server_path.is_file():
        raw_srv = server_path.read_text(encoding="utf-8")
        if "\u2014" in raw_srv:
            errors.append("em_dash_detected:server.json")
        srv = json.loads(raw_srv)
        for req_key in ("$schema", "name", "description", "version", "repository", "packages"):
            if req_key not in srv:
                errors.append(f"server_json_missing_key:{req_key}")
    else:
        errors.append("missing_file:server.json")

    # Validate llms.txt discovery manifest
    llms_path = root / "llms.txt"
    if llms_path.is_file():
        raw_llms = llms_path.read_text(encoding="utf-8")
        if "\u2014" in raw_llms:
            errors.append("em_dash_detected:llms.txt")
    else:
        errors.append("missing_file:llms.txt")

    return {
        "schema_id": "universal.directory_validation_report.v1",
        "ok": not errors,
        "error_count": len(errors),
        "errors": errors,
        "counts": counts,
        "csv_rows": csv_rows_count,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate directory JSON/CSV/manifest schemas and HTTPS URLs."
    )
    parser.add_argument("--root", default=".", help="Directory repository root.")
    parser.add_argument("--grid", default=None, help="Optional directory_grid.json path.")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    grid = _load_grid(root, args.grid)
    indent = int(_axis(grid, "json_indent_spaces"))
    report = validate_directory(root, grid=grid)
    print(json.dumps(report, indent=indent, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
