"""Keyless stdlib client and normalizer for api.grants.gov/v1/api/search2."""

from __future__ import annotations

import json
import urllib.request
from typing import Any, Dict, List

SEARCH_ENDPOINT = "https://api.grants.gov/v1/api/search2"
DETAIL_URL_PREFIX = "https://www.grants.gov/search-results-detail/"


def normalize_grants_response(
    payload: Dict[str, Any],
    *,
    query: str,
    verified_date: str,
    max_title_chars: int,
) -> List[Dict[str, Any]]:
    """Normalize Grants.gov search2 JSON response without inventing award amounts or dates."""
    if not isinstance(payload, dict):
        return []
    hits = payload.get("data", {}).get("oppHits", [])
    if not isinstance(hits, list):
        return []
    normalized: List[Dict[str, Any]] = []
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        opp_id = str(hit.get("id") or "").strip()
        number = str(hit.get("number") or "").strip()
        title = str(hit.get("title") or "").replace("\n", " ").replace("\u2014", "-").strip()[:max_title_chars]
        if not opp_id or not title:
            continue
        agency = str(hit.get("agency") or "").replace("\n", " ").replace("\u2014", "-").strip()
        open_date = str(hit.get("openDate") or "").strip() or None
        close_date = str(hit.get("closeDate") or "").strip() or None
        status = str(hit.get("oppStatus") or "").strip().lower() or "unknown"
        normalized.append(
            {
                "id": opp_id,
                "opp_number": number,
                "title": title,
                "agency": agency,
                "status": status,
                "open_date": open_date,
                "close_date": close_date,
                "url": DETAIL_URL_PREFIX + opp_id,
                "query": query,
                "verified_date": verified_date,
            }
        )
    return normalized


def fetch_grants_opportunities(
    query: str,
    *,
    rows: int,
    timeout_seconds: int,
    verified_date: str,
    max_title_chars: int,
) -> List[Dict[str, Any]]:
    """Execute a keyless read-only POST query against Grants.gov search2 API."""
    body = json.dumps({"rows": rows, "keyword": query, "oppStatuses": "posted"}).encode("utf-8")
    req = urllib.request.Request(
        SEARCH_ENDPOINT,
        data=body,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "ai-startup-credits-directory/2.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    return normalize_grants_response(
        raw,
        query=query,
        verified_date=verified_date,
        max_title_chars=max_title_chars,
    )
