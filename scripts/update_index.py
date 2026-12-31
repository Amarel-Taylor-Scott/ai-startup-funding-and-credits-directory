"""Stdlib-only updater for AI startup funding, credits, keyless Grants.gov opportunities & free-tier directory."""

from __future__ import annotations

import csv
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

try:
    from .grants_gov_client import fetch_grants_opportunities
except ImportError:
    from grants_gov_client import fetch_grants_opportunities

DELAY_SECONDS_KEY = "request_delay_seconds"


def _param_float(grid: Dict[str, Any], key: str) -> float:
    axis = grid["parameters"][key]
    val = float(axis["active"])
    if val < float(axis["low"]) or val > float(axis["high"]):
        raise ValueError(f"axis_out_of_bounds:{key}")
    return val


def _param(grid: Dict[str, Any], key: str) -> int:
    axis = grid["parameters"][key]
    val = int(axis["active"])
    if val < int(axis["low"]) or val > int(axis["high"]):
        raise ValueError(f"axis_out_of_bounds:{key}")
    return val


def _neutralize_csv(value: Any, prefixes: Sequence[str]) -> str:
    text = "" if value is None else str(value)
    if text and any(text.startswith(p) for p in prefixes):
        return "'" + text
    return text


def _fetch_gh(query: str, per_page: int, timeout_s: int) -> List[Dict[str, Any]]:
    url = (
        "https://api.github.com/search/repositories?q="
        + urllib.parse.quote(query)
        + "&sort=stars&order=desc&per_page="
        + str(per_page)
    )
    headers = {"User-Agent": "ai-startup-credits-directory/2.0", "Accept": "application/vnd.github+json"}
    tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return list(json.loads(resp.read().decode("utf-8")).get("items", []))


def _extract_spdx(item: Dict[str, Any]) -> str:
    lic = item.get("license")
    if isinstance(lic, dict):
        spdx = str(lic.get("spdx_id") or "").strip()
        if spdx and spdx.upper() != "NOASSERTION":
            return spdx
    return "unknown"


def _load_prior_index(root: Path) -> Dict[str, Any]:
    idx_path = root / "index.json"
    if not idx_path.exists():
        return {}
    try:
        loaded = json.loads(idx_path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def build_index(
    root: Path,
    grid: Dict[str, Any],
    *,
    gh_fetcher: Optional[Callable[[str, int, int], List[Dict[str, Any]]]] = None,
    grants_fetcher: Optional[Callable[..., List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    per_page = _param(grid, "per_query_limit")
    desc_cap = _param(grid, "max_description_chars")
    timeout_s = _param(grid, "http_timeout_seconds")
    indent = _param(grid, "json_indent_spaces")
    min_stars = _param(grid, "min_stars") if "min_stars" in grid.get("parameters", {}) else 0
    delay_s = _param_float(grid, DELAY_SECONDS_KEY) if DELAY_SECONDS_KEY in grid.get("parameters", {}) else 0.0
    grants_rows = _param(grid, "grants_gov_rows_per_query") if "grants_gov_rows_per_query" in grid.get("parameters", {}) else 0
    max_title_chars = _param(grid, "max_grants_title_chars") if "max_grants_title_chars" in grid.get("parameters", {}) else desc_cap
    csv_prefixes = tuple(str(x) for x in grid.get("parameters", {}).get("csv_formula_prefixes", {}).get("active", ["=", "+", "-", "@", "\t", "\r"]))
    deny_terms = [str(x).lower() for x in grid.get("deny_substrings", [])]
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    prior = _load_prior_index(root)
    prior_repos: Dict[str, Dict[str, Any]] = {
        str(r.get("repo")): dict(r)
        for r in prior.get("community_lists", [])
        if isinstance(r, dict) and r.get("repo")
    }
    prior_grants: Dict[str, Dict[str, Any]] = {
        str(g.get("id")): dict(g)
        for g in prior.get("posted_federal_grants", [])
        if isinstance(g, dict) and g.get("id")
    }

    official = list(grid.get("official_programs", []))
    checked: List[Dict[str, Any]] = []
    checked_path = root / "config" / "checked_opportunities.json"
    if checked_path.is_file():
        # Rows read by hand on the organiser's own page. This program never changes their dates.
        checked = [dict(r) for r in json.loads(checked_path.read_text(encoding="utf-8")).get("rows", []) if isinstance(r, dict)]
    repos_map: Dict[str, Dict[str, Any]] = {}
    gh_errors: List[str] = []
    use_gh = gh_fetcher or _fetch_gh

    gh_queries = list(grid.get("github_queries", []))
    for idx, q in enumerate(gh_queries):
        if idx > 0 and delay_s > 0.0 and gh_fetcher is None:
            time.sleep(delay_s)
        try:
            items = use_gh(str(q), per_page, timeout_s)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            gh_errors.append(f"gh:{type(exc).__name__}")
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
                "stars": stars,
                "spdx_id": _extract_spdx(it),
                "pushed_at": str(it.get("pushed_at") or "").split("T")[0],
                "description": str(it.get("description") or "").replace("\n", " ").replace("\u2014", "-")[:desc_cap],
                "verified_date": today,
                "stale_preserved": False,
            }

    if gh_errors:
        for fn, old_row in prior_repos.items():
            if fn not in repos_map:
                preserved = dict(old_row)
                preserved.setdefault("spdx_id", "unknown")
                preserved["stale_preserved"] = True
                repos_map[fn] = preserved

    grants_map: Dict[str, Dict[str, Any]] = {}
    grants_errors: List[str] = []
    use_grants = grants_fetcher or fetch_grants_opportunities
    grants_queries = list(grid.get("grants_gov_queries", []))
    for q in grants_queries:
        if grants_rows <= 0:
            break
        try:
            hits = use_grants(
                str(q),
                rows=grants_rows,
                timeout_seconds=timeout_s,
                verified_date=today,
                max_title_chars=max_title_chars,
            )
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            grants_errors.append(f"grants:{type(exc).__name__}")
            continue
        for h in hits:
            gid = str(h.get("id") or "").strip()
            if not gid or gid in grants_map:
                continue
            row = dict(h)
            row["stale_preserved"] = False
            grants_map[gid] = row

    if grants_errors:
        for gid, old_g in prior_grants.items():
            if gid not in grants_map:
                preserved_g = dict(old_g)
                preserved_g["stale_preserved"] = True
                grants_map[gid] = preserved_g

    repos = sorted(repos_map.values(), key=lambda x: int(x.get("stars", 0)), reverse=True)
    grants = sorted(grants_map.values(), key=lambda x: (str(x.get("close_date") or "9999"), str(x.get("id"))))
    errors = gh_errors + grants_errors

    payload = {
        "schema_id": "universal.public_funding_credits_index.v2",
        "repo": "Amarel-Taylor-Scott/ai-startup-funding-and-credits-directory",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "disclaimer": "Verify live eligibility, credit caps, and deadlines on each official program page.",
        "official_programs_count": len(official),
        "community_lists_count": len(repos),
        "posted_federal_grants_count": len(grants),
        "fetch_errors": errors,
        "checked_opportunities_count": len(checked),
        "checked_opportunities": checked,
        "official_programs": official,
        "community_lists": repos,
        "posted_federal_grants": grants,
    }
    (root / "index.json").write_text(json.dumps(payload, indent=indent) + "\n", encoding="utf-8")

    with (root / "catalog.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(
            fh,
            fieldnames=[
                "kind",
                "name",
                "category",
                "url",
                "stars",
                "spdx_id",
                "bootstrapped_no_vc_required",
                "expires_on",
                "note",
                "verified_date",
                "stale_preserved",
            ],
        )
        w.writeheader()
        for p in official:
            w.writerow(
                {
                    "kind": "official_program",
                    "name": _neutralize_csv(p["name"], csv_prefixes),
                    "category": _neutralize_csv(p["category"], csv_prefixes),
                    "url": _neutralize_csv(p["url"], csv_prefixes),
                    "stars": "",
                    "spdx_id": "",
                    "bootstrapped_no_vc_required": p.get("bootstrapped_no_vc_required", ""),
                    "expires_on": _neutralize_csv(p.get("expires_on") or "", csv_prefixes),
                    "note": _neutralize_csv(p["note"], csv_prefixes),
                    "verified_date": p.get("verified_date", today),
                    "stale_preserved": False,
                }
            )
        for r in repos:
            w.writerow(
                {
                    "kind": "community_repo",
                    "name": _neutralize_csv(r["repo"], csv_prefixes),
                    "category": "community_list",
                    "url": _neutralize_csv(r["url"], csv_prefixes),
                    "stars": r["stars"],
                    "spdx_id": _neutralize_csv(r.get("spdx_id", "unknown"), csv_prefixes),
                    "bootstrapped_no_vc_required": "",
                    "expires_on": "",
                    "note": _neutralize_csv(r["description"], csv_prefixes),
                    "verified_date": r["verified_date"],
                    "stale_preserved": bool(r.get("stale_preserved", False)),
                }
            )
        for g in grants:
            w.writerow(
                {
                    "kind": "federal_grant",
                    "name": _neutralize_csv(f"{g.get('opp_number', '')} {g['title']}".strip(), csv_prefixes),
                    "category": "non_dilutive_grants",
                    "url": _neutralize_csv(g["url"], csv_prefixes),
                    "stars": "",
                    "spdx_id": "",
                    "bootstrapped_no_vc_required": True,
                    "expires_on": _neutralize_csv(g.get("close_date") or "", csv_prefixes),
                    "note": _neutralize_csv(g.get("agency", ""), csv_prefixes),
                    "verified_date": g["verified_date"],
                    "stale_preserved": bool(g.get("stale_preserved", False)),
                }
            )

    md = [
        "# AI Startup Funding, Cloud Credits, Grants & Free Tiers Directory",
        "",
        f"Updated `{today}` (`{len(checked)}` rows read by hand + `{len(official)}` official programs + `{len(repos)}` community-maintained GitHub lists + `{len(grants)}` posted Grants.gov opportunities).",
        "No fabricated dollar amounts or deadlines: always verify live terms directly on the official page.",
        "Machine-readable JSON for zero-credential agents: `index.json` | Formula-safe export: `catalog.csv`.",
        "",
    ]
    if checked:
        days = sorted({str(r.get("checked_on") or "") for r in checked})
        md += [
            "## Read by hand: sums, closing dates and AI rules",
            f"`{len(checked)}` rows. Each one was read on the organiser's own page on the day in its last column (all of them on {', '.join(f'`{d}`' for d in days)}). The daily program does not touch these rows or their dates: a row is as old as its date says. Open the link before you rely on it.",
            "The AI rule says whether the organiser allows AI help in the application or entry, in the organiser's words where they are quoted.",
            "",
        ]
        kinds: List[str] = []
        for r in checked:
            if str(r.get("what")) not in kinds:
                kinds.append(str(r.get("what")))
        for kind in kinds:
            md += [f"### {kind.capitalize()}", "| Name | Sum | Closes | AI rule | Checked |", "| :--- | :--- | :--- | :--- | :--- |"]
            for r in checked:
                if str(r.get("what")) != kind:
                    continue
                cell = lambda key: str(r.get(key) or "").replace("|", "/")
                md.append(f"| [{cell('name')}]({r.get('link')}) | {cell('sum')} | {cell('closes')} | {cell('ai_rule')} | `{cell('checked_on')}` |")
            md.append("")
    md += [
        "## Official Startup Programs, Credits & Non-Dilutive Grants",
        "| Program | Category | VC-Free? | Terms Checked | Official Link | Notes |",
        "| :--- | :--- | :---: | :--- | :--- | :--- |",
    ]
    for p in official:
        vc_free = "yes" if p.get("bootstrapped_no_vc_required") else "partner"
        tdate = p.get("terms_last_checked", p.get("verified_date", today))
        md.append(f"| **{p['name']}** | `{p['category']}` | `{vc_free}` | `{tdate}` | [{p['url']}]({p['url']}) | {p['note']} |")

    md += [
        "",
        "## Keyless Live Federal Grants (Grants.gov `search2`)",
        "| Opportunity | Agency | Close Date | Status | Link |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for g in grants:
        title_clean = str(g["title"]).replace("|", "/")
        agency_clean = str(g.get("agency", "")).replace("|", "/")
        close_str = g.get("close_date") or "unspecified"
        md.append(f"| **{g.get('opp_number') or g['id']}**: {title_clean} | {agency_clean} | `{close_str}` | `{g.get('status', 'posted')}` | [Detail]({g['url']}) |")

    md += ["", "## Top Community Lists & Free-Tier Trackers (Live GitHub API)", "| Repository | Stars | License | Last Push | Description |", "| :--- | ---: | :--- | :--- | :--- |"]
    for r in repos:
        spdx = r.get("spdx_id", "unknown")
        stale_tag = " *(cached)*" if r.get("stale_preserved") else ""
        md.append(f"| [{r['repo']}]({r['url']}){stale_tag} | {int(r['stars']):,} | `{spdx}` | `{r['pushed_at']}` | {str(r['description']).replace('|','/')} |")
    md += [
        "",
        "---",
        "Companion application skills: [startup-credits-and-application-skills](https://github.com/Amarel-Taylor-Scott/startup-credits-and-application-skills)",
        "| Teleion Labs: [teleionlabs.com](https://teleionlabs.com/) | Benchmarks: [benchmarks.teleionlabs.com/portfolio/](https://benchmarks.teleionlabs.com/portfolio/)",
    ]
    (root / "README.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return {"official_programs": len(official), "community_lists": len(repos), "posted_federal_grants": len(grants), "errors": len(errors)}


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    grid = json.loads((root / "config" / "directory_grid.json").read_text(encoding="utf-8"))
    print(json.dumps(build_index(root, grid)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
