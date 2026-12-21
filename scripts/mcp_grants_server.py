"""Zero-key Grants.gov & directory JSON-RPC 2.0 stdio MCP query adapter (pure stdlib)."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

try:
    from .grants_gov_client import fetch_grants_opportunities
except ImportError:
    from grants_gov_client import fetch_grants_opportunities

LIVE_DISCLAIMER = "Verify live eligibility, credit caps, and deadlines directly on the official page."


def _axis(grid: Dict[str, Any], key: str) -> Any:
    return grid["parameters"][key]["active"]


def _load_grid(root: Path, grid_path: Optional[str | Path] = None) -> Dict[str, Any]:
    path = Path(grid_path) if grid_path else root / "config" / "directory_grid.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _clamp_limit(raw_limit: Any, grid: Dict[str, Any]) -> int:
    default_lim = int(_axis(grid, "mcp_default_search_limit"))
    max_lim = int(_axis(grid, "mcp_max_search_limit"))
    if raw_limit is None or isinstance(raw_limit, bool):
        return default_lim
    try:
        val = int(raw_limit)
    except (TypeError, ValueError):
        return default_lim
    if val < 1:
        return 1
    if val > max_lim:
        return max_lim
    return val


def _tool_definitions(grid: Dict[str, Any]) -> List[Dict[str, Any]]:
    default_lim = int(_axis(grid, "mcp_default_search_limit"))
    max_lim = int(_axis(grid, "mcp_max_search_limit"))
    return [
        {
            "name": "search_directory_programs",
            "description": "Search curated official startup credit/grant programs and community lists in index.json (offline, zero credentials).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Optional substring query across name, category, and notes."},
                    "category": {"type": "string", "description": "Optional exact category filter (e.g. cloud_credits, non_dilutive_grants)."},
                    "bootstrapped_only": {"type": "boolean", "description": "Filter official programs to VC-free / bootstrapped-eligible entries."},
                    "limit": {"type": "integer", "minimum": 1, "maximum": max_lim, "default": default_lim},
                },
            },
        },
        {
            "name": "search_cached_federal_grants",
            "description": "Search cached posted federal opportunities from Grants.gov stored in index.json (offline, zero credentials).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Optional keyword query across title, agency, and opportunity number."},
                    "agency": {"type": "string", "description": "Optional agency substring filter."},
                    "limit": {"type": "integer", "minimum": 1, "maximum": max_lim, "default": default_lim},
                },
            },
        },
        {
            "name": "query_live_grants_gov",
            "description": "Execute a read-only zero-key POST search against api.grants.gov/v1/api/search2 for posted federal grant opportunities.",
            "inputSchema": {
                "type": "object",
                "required": ["keyword"],
                "properties": {
                    "keyword": {"type": "string", "description": "Keyword phrase to search on Grants.gov."},
                    "limit": {"type": "integer", "minimum": 1, "maximum": max_lim, "default": default_lim},
                },
            },
        },
    ]


def _load_index(root: Path) -> Dict[str, Any]:
    path = root / "index.json"
    if not path.is_file():
        return {"official_programs": [], "community_lists": [], "posted_federal_grants": []}
    return json.loads(path.read_text(encoding="utf-8"))


def _execute_tool(
    tool_name: str,
    arguments: Dict[str, Any],
    root: Path,
    grid: Dict[str, Any],
    *,
    live_fetcher: Optional[Callable[..., List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    limit = _clamp_limit(arguments.get("limit"), grid)
    if tool_name == "search_directory_programs":
        idx = _load_index(root)
        q = str(arguments.get("query") or "").strip().lower()
        cat = str(arguments.get("category") or "").strip().lower()
        boot_only = bool(arguments.get("bootstrapped_only", False))
        matches: List[Dict[str, Any]] = []
        for item in idx.get("official_programs", []):
            if boot_only and not bool(item.get("bootstrapped_no_vc_required")):
                continue
            if cat and str(item.get("category") or "").lower() != cat:
                continue
            hay = " ".join(
                str(item.get(k) or "") for k in ("name", "category", "note", "url")
            ).lower()
            if q and q not in hay:
                continue
            matches.append({"kind": "official_program", **item})
            if len(matches) >= limit:
                break
        if not boot_only and not cat and len(matches) < limit:
            for item in idx.get("community_lists", []):
                hay = " ".join(
                    str(item.get(k) or "") for k in ("repo", "description", "url", "spdx_id")
                ).lower()
                if q and q not in hay:
                    continue
                matches.append({"kind": "community_list", **item})
                if len(matches) >= limit:
                    break
        return {
            "tool": tool_name,
            "count": len(matches),
            "disclaimer": LIVE_DISCLAIMER,
            "items": matches,
        }

    if tool_name == "search_cached_federal_grants":
        idx = _load_index(root)
        q = str(arguments.get("query") or "").strip().lower()
        agency_filter = str(arguments.get("agency") or "").strip().lower()
        matches = []
        for item in idx.get("posted_federal_grants", []):
            if agency_filter and agency_filter not in str(item.get("agency") or "").lower():
                continue
            hay = " ".join(
                str(item.get(k) or "") for k in ("opp_number", "title", "agency", "query", "status")
            ).lower()
            if q and q not in hay:
                continue
            matches.append(item)
            if len(matches) >= limit:
                break
        return {
            "tool": tool_name,
            "count": len(matches),
            "disclaimer": LIVE_DISCLAIMER,
            "items": matches,
        }

    if tool_name == "query_live_grants_gov":
        keyword = str(arguments.get("keyword") or "").strip()
        if not keyword:
            raise ValueError("keyword is required for query_live_grants_gov")
        fetcher = live_fetcher or fetch_grants_opportunities
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        rows = fetcher(
            keyword,
            rows=limit,
            timeout_seconds=int(_axis(grid, "http_timeout_seconds")),
            verified_date=today,
            max_title_chars=int(_axis(grid, "max_grants_title_chars")),
        )
        return {
            "tool": tool_name,
            "keyword": keyword,
            "count": len(rows),
            "source": "https://api.grants.gov/v1/api/search2",
            "disclaimer": LIVE_DISCLAIMER,
            "items": rows,
        }

    raise KeyError(f"Unknown tool: {tool_name}")


def _jsonrpc_error(req_id: Any, code: int, message: str, version: str) -> Dict[str, Any]:
    return {
        "jsonrpc": version,
        "id": req_id,
        "error": {"code": code, "message": message},
    }


def handle_jsonrpc_request(
    request: Any,
    root: Path,
    grid: Dict[str, Any],
    *,
    live_fetcher: Optional[Callable[..., List[Dict[str, Any]]]] = None,
) -> Optional[Dict[str, Any]]:
    """Process one JSON-RPC 2.0 MCP message and return a response dict (or None for notifications)."""
    version = str(_axis(grid, "mcp_jsonrpc_version"))
    err_invalid_req = int(_axis(grid, "mcp_err_invalid_request"))
    err_not_found = int(_axis(grid, "mcp_err_method_not_found"))
    err_invalid_params = int(_axis(grid, "mcp_err_invalid_params"))
    err_internal = int(_axis(grid, "mcp_err_internal"))

    if not isinstance(request, dict) or request.get("jsonrpc") != version:
        return _jsonrpc_error(None, err_invalid_req, "Invalid JSON-RPC 2.0 request envelope.", version)

    req_id = request.get("id")
    method = str(request.get("method") or "")
    params = request.get("params") if isinstance(request.get("params"), dict) else {}

    if method == "notifications/initialized" and "id" not in request:
        return None

    if method == "ping":
        return {"jsonrpc": version, "id": req_id, "result": {}}

    if method == "initialize":
        return {
            "jsonrpc": version,
            "id": req_id,
            "result": {
                "protocolVersion": str(_axis(grid, "mcp_protocol_version")),
                "capabilities": {"tools": {}},
                "serverInfo": {
                    "name": str(_axis(grid, "mcp_server_name")),
                    "version": str(_axis(grid, "mcp_server_version")),
                },
            },
        }

    if method == "tools/list":
        return {
            "jsonrpc": version,
            "id": req_id,
            "result": {"tools": _tool_definitions(grid)},
        }

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not tool_name or not isinstance(arguments, dict):
            return _jsonrpc_error(req_id, err_invalid_params, "tools/call requires name and arguments object.", version)
        try:
            payload = _execute_tool(tool_name, arguments, root, grid, live_fetcher=live_fetcher)
        except KeyError as exc:
            return _jsonrpc_error(req_id, err_not_found, str(exc), version)
        except ValueError as exc:
            return _jsonrpc_error(req_id, err_invalid_params, str(exc), version)
        except Exception as exc:
            return _jsonrpc_error(req_id, err_internal, f"{type(exc).__name__}: {exc}", version)
        return {
            "jsonrpc": version,
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": json.dumps(payload, sort_keys=True)}],
                "structuredContent": payload,
                "isError": False,
            },
        }

    return _jsonrpc_error(req_id, err_not_found, f"Unsupported method: {method}", version)


def serve_stdio(
    root: Path,
    grid: Dict[str, Any],
    *,
    live_fetcher: Optional[Callable[..., List[Dict[str, Any]]]] = None,
) -> int:
    """Serve newline-delimited JSON-RPC 2.0 MCP requests over stdin/stdout."""
    version = str(_axis(grid, "mcp_jsonrpc_version"))
    err_parse = int(_axis(grid, "mcp_err_parse"))
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            resp: Optional[Dict[str, Any]] = _jsonrpc_error(None, err_parse, f"Parse error: {exc}", version)
        else:
            resp = handle_jsonrpc_request(req, root, grid, live_fetcher=live_fetcher)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, sort_keys=True) + "\n")
            sys.stdout.flush()
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Zero-key Grants.gov and startup funding directory stdio MCP server."
    )
    parser.add_argument("--root", default=".", help="Directory repository root.")
    parser.add_argument("--grid", default=None, help="Optional directory_grid.json path.")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    grid = _load_grid(root, args.grid)
    return serve_stdio(root, grid)


if __name__ == "__main__":
    raise SystemExit(main())
