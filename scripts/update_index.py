"""Stdlib-only updater for AI startup funding, grants, credits & free-tier directory."""

from __future__ import annotations

import csv
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


def _param(grid: Dict[str, Any], key: str) -> int:
    axis = grid["parameters"][key]
    val = int(axis["active"])
    if val < int(axis["low"]) or val > int(axis["high"]):
        raise ValueError(f"axis_out_of_bounds:{key}")
    return val


def _fetch_gh(query: str, per_page: int, timeout_s: int) -> List[Dict[str, Any]]:
    url = (
        "https://api.github.com/search/repositories?q="
        + urllib.parse.quote(query)
        + "&sort=stars&order=desc&per_page="
        + str(per_page)
    )
    headers = {"User-Agent": "ai-startup-credits-directory/1.0", "Accept": "application/vnd.github+json"}
    tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return list(json.loads(resp.read().decode("utf-8")).get("items", []))


def build_index(root: Path, grid: Dict[str, Any]) -> Dict[str, Any]:
    per_page = _param(grid, "per_query_limit")
    desc_cap = _param(grid, "max_description_chars")
    timeout_s = _param(grid, "http_timeout_seconds")
    indent = _param(grid, "json_indent_spaces")
    min_stars = _param(grid, "min_stars") if "min_stars" in grid.get("parameters", {}) else 0
    deny_terms = [str(x).lower() for x in grid.get("deny_substrings", [])]
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    official = list(grid.get("official_programs", []))
    repos_map: Dict[str, Dict[str, Any]] = {}
    errors: List[str] = []

    for q in grid.get("github_queries", []):
        try:
            items = _fetch_gh(str(q), per_page, timeout_s)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            errors.append(type(exc).__name__)
            continue
        for it in items:
            fn = str(it.get("full_name") or "").strip()
            if not fn or fn in repos_map:
                continue
            stars = int(it.get("stargazers_count") or 0)
            if stars < min_stars:
                continue
            low_blob = f"{fn} {it.get('description') or ''}".lower()
            if any(term in low_blob for term in deny_terms):
                continue
            repos_map[fn] = {
                "repo": fn,
                "url": str(it.get("html_url") or ""),
                "stars": int(it.get("stargazers_count") or 0),
                "pushed_at": str(it.get("pushed_at") or "").split("T")[0],
                "description": str(it.get("description") or "").replace("\n", " ").replace("\u2014", "-")[:desc_cap],
                "verified_date": today,
            }

    repos = sorted(repos_map.values(), key=lambda x: x["stars"], reverse=True)
    payload = {
        "schema_id": "universal.public_funding_credits_index.v1",
        "repo": "Amarel-Taylor-Scott/ai-startup-funding-and-credits-directory",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "disclaimer": "Verify live eligibility, credit caps, and deadlines on each official program page.",
        "official_programs_count": len(official),
        "community_lists_count": len(repos),
        "fetch_errors": errors,
        "official_programs": official,
        "community_lists": repos,
    }
    (root / "index.json").write_text(json.dumps(payload, indent=indent) + "\n", encoding="utf-8")

    with (root / "catalog.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["kind", "name", "category", "url", "stars", "bootstrapped_no_vc_required", "note", "verified_date"])
        w.writeheader()
        for p in official:
            w.writerow({"kind": "official_program", "name": p["name"], "category": p["category"], "url": p["url"], "stars": "", "bootstrapped_no_vc_required": p.get("bootstrapped_no_vc_required", ""), "note": p["note"], "verified_date": p.get("verified_date", today)})
        for r in repos:
            w.writerow({"kind": "community_repo", "name": r["repo"], "category": "community_list", "url": r["url"], "stars": r["stars"], "bootstrapped_no_vc_required": "", "note": r["description"], "verified_date": r["verified_date"]})

    md = [
        "# AI Startup Funding, Cloud Credits, Grants & Free Tiers Directory",
        "",
        f"Updated `{today}` (`{len(official)}` official programs + `{len(repos)}` community-maintained GitHub lists).",
        "No fabricated dollar amounts or deadlines: always verify live terms directly on the official page.",
        "Machine-readable JSON for zero-credential agents: `index.json` | Flat export: `catalog.csv`.",
        "",
        "## Official Startup Programs, Credits & Non-Dilutive Grants",
        "| Program | Category | VC-Free? | Verified | Official Link | Notes |",
        "| :--- | :--- | :---: | :--- | :--- | :--- |",
    ]
    for p in official:
        vc_free = "yes" if p.get("bootstrapped_no_vc_required") else "partner"
        vdate = p.get("verified_date", today)
        md.append(f"| **{p['name']}** | `{p['category']}` | `{vc_free}` | `{vdate}` | [{p['url']}]({p['url']}) | {p['note']} |")
    md += ["", "## Top Community Lists & Free-Tier Trackers (Live GitHub API)", "| Repository | Stars | Last Push | Description |", "| :--- | ---: | :--- | :--- |"]
    for r in repos:
        md.append(f"| [{r['repo']}]({r['url']}) | {r['stars']:,} | `{r['pushed_at']}` | {r['description'].replace('|','/')} |")
    md += [
        "",
        "---",
        "Companion application skills: [startup-credits-and-application-skills](https://github.com/Amarel-Taylor-Scott/startup-credits-and-application-skills)",
        "| Teleion Labs: [teleionlabs.com](https://teleionlabs.com/) | Benchmarks: [benchmarks.teleionlabs.com/portfolio/](https://benchmarks.teleionlabs.com/portfolio/)",
    ]
    (root / "README.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return {"official_programs": len(official), "community_lists": len(repos), "errors": len(errors)}


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    grid = json.loads((root / "config" / "directory_grid.json").read_text(encoding="utf-8"))
    print(json.dumps(build_index(root, grid)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
