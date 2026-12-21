import ast
import hashlib
import json
import re
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from grants_gov_client import normalize_grants_response  # noqa: E402
from mcp_grants_server import handle_jsonrpc_request  # noqa: E402
from update_index import build_index  # noqa: E402
from validate_directory import validate_directory  # noqa: E402

ALLOWED_NUMBERS = {0, 1, -1, 0.0, 1.0}


def test_zero_hardcoded_numeric_literals_and_no_em_dash():
    scripts_dir = ROOT / "scripts"
    offenders = []
    em_dashes = []
    for script in sorted(scripts_dir.glob("*.py")):
        text = script.read_text(encoding="utf-8")
        if "\u2014" in text:
            em_dashes.append(script.name)
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
                if node.value not in ALLOWED_NUMBERS:
                    offenders.append(f"{script.name}:{node.lineno}:{node.value}")
    assert not offenders, f"Hardcoded numeric literals found: {offenders}"
    assert not em_dashes, f"Em dashes found: {em_dashes}"


def test_normalize_grants_response_and_csv_neutralization(tmp_path):
    sample = {
        "errorcode": 0,
        "data": {
            "oppHits": [
                {
                    "id": "320753",
                    "number": "PD-19-127Y",
                    "title": "=SUM(1,2) Augmented Intelligence",
                    "agency": "NSF",
                    "openDate": "09/19/2019",
                    "closeDate": "02/10/2027",
                    "oppStatus": "posted",
                }
            ]
        },
    }
    hits = normalize_grants_response(sample, query="artificial intelligence", verified_date="2026-12-20", max_title_chars=160)
    assert len(hits) == 1
    assert hits[0]["url"].endswith("320753")

    grid = json.loads((ROOT / "config" / "directory_grid.json").read_text(encoding="utf-8"))

    def fake_gh(query, per_page, timeout_s):
        return [
            {
                "full_name": "org/awesome-credits",
                "html_url": "https://github.com/org/awesome-credits",
                "stargazers_count": 250,
                "license": {"spdx_id": "MIT"},
                "pushed_at": "2026-12-19T00:00:00Z",
                "description": "+Dangerous formula description",
            }
        ]

    def fake_grants(query, **kwargs):
        return hits

    res = build_index(tmp_path, grid, gh_fetcher=fake_gh, grants_fetcher=fake_grants)
    assert res["errors"] == 0
    assert res["community_lists"] == 1
    assert res["posted_federal_grants"] == 1
    csv_text = (tmp_path / "catalog.csv").read_text(encoding="utf-8")
    assert "'+Dangerous formula description" in csv_text
    assert "'=SUM(1,2)" not in csv_text or "PD-19-127Y" in csv_text
    idx = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert idx["community_lists"][0]["spdx_id"] == "MIT"

    # Simulate HTTP errors on second run -> prior entries MUST be preserved with stale_preserved=True
    def fail_gh(query, per_page, timeout_s):
        raise urllib.error.URLError("rate_limited")

    def fail_grants(query, **kwargs):
        raise urllib.error.URLError("timeout")

    res2 = build_index(tmp_path, grid, gh_fetcher=fail_gh, grants_fetcher=fail_grants)
    assert res2["community_lists"] == 1
    assert res2["posted_federal_grants"] == 1
    assert res2["errors"] > 0
    idx2 = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert idx2["community_lists"][0]["stale_preserved"] is True
    assert idx2["posted_federal_grants"][0]["stale_preserved"] is True


def test_agent_discovery_manifests_hygiene_and_no_secrets():
    llms_path = ROOT / "llms.txt"
    server_path = ROOT / "server.json"
    assert llms_path.is_file()
    assert server_path.is_file()

    llms_text = llms_path.read_text(encoding="utf-8")
    server_text = server_path.read_text(encoding="utf-8")
    forbidden_hashes = {
        "87a22a7f8241982e3c236f2232fe52e3570f41a24a425b57030bd8da39edfec7",
        "9645bb6df29bd605480eb866166cc5b1712e0a7510911dfc8a2818455edbd161",
        "6ca743dc9b2d33c9262a1df8728509f85b89f90fabebb0ffa679cb2a400049e9",
        "e279a3467af432a96f39d0520b62e60baeac053cb268a2890e1566c541c35f70",
        "a2105da115858d15ee9eed17e6c79ca72f21feed355caaaa894281bdf46bf3e8",
    }
    for name, text in (("llms.txt", llms_text), ("server.json", server_text)):
        assert "\u2014" not in text, f"Em dash found in {name}"
        tokens = re.findall(r"[a-z0-9]+", text.lower())
        for width in (1, 2, 3):
            for idx in range(max(0, len(tokens) - width + 1)):
                window = tokens[idx : idx + width]
                for candidate in (" ".join(window), "".join(window)):
                    digest = hashlib.sha256(candidate.encode("utf-8")).hexdigest()
                    assert digest not in forbidden_hashes, f"Forbidden token found in {name}"

    assert "https://raw.githubusercontent.com/Amarel-Taylor-Scott/ai-startup-funding-and-credits-directory/main/index.json" in llms_text
    assert "catalog.csv" in llms_text
    assert "https://teleionlabs.com/" in llms_text
    assert "https://benchmarks.teleionlabs.com/portfolio/" in llms_text
    assert "https://amarel-taylor-scott.github.io/playgrounds/" in llms_text
    assert "verify live eligibility, credit caps, and deadlines on each official program page" in llms_text.lower()

    server_payload = json.loads(server_text)
    for key in ("$schema", "name", "description", "version", "repository", "packages"):
        assert key in server_payload
    assert server_payload["repository"]["source"] == "github"
    assert not re.search(r"(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|sk-[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]+)", server_text)


def test_validate_directory_passes_live_repo_and_catches_bad_rows(tmp_path):
    report = validate_directory(ROOT)
    assert report["ok"] is True, report["errors"]
    assert report["counts"]["official_programs"] >= 20
    assert report["counts"]["community_lists"] >= 1
    assert report["counts"]["posted_federal_grants"] >= 1

    # Synthetic broken directory fails closed on non-https link, duplicate URL, and unescaped CSV formula
    grid = json.loads((ROOT / "config" / "directory_grid.json").read_text(encoding="utf-8"))
    (tmp_path / "index.json").write_text(
        json.dumps(
            {
                "official_programs": [
                    {"name": "Bad Scheme", "category": "cloud_credits", "url": "http://insecure.example.org", "verified_date": "2026-12-20"},
                    {"name": "Dup A", "category": "cloud_credits", "url": "https://dup.example.org", "verified_date": "2026-12-20"},
                    {"name": "Dup B", "category": "cloud_credits", "url": "https://dup.example.org/", "verified_date": "2026-12-20"},
                ],
                "community_lists": [],
                "posted_federal_grants": [],
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "catalog.csv").write_text("col1,col2\n=EVIL(),ok\n", encoding="utf-8")
    (tmp_path / "server.json").write_text("{}", encoding="utf-8")
    (tmp_path / "llms.txt").write_text("ok\n", encoding="utf-8")

    bad_report = validate_directory(tmp_path, grid=grid)
    assert bad_report["ok"] is False
    assert any("disallowed_scheme:http" in e for e in bad_report["errors"])
    assert any("duplicate_url:official_programs" in e for e in bad_report["errors"])
    assert any("csv_unescaped_formula" in e for e in bad_report["errors"])
    assert any("server_json_missing_key" in e for e in bad_report["errors"])


def test_zero_key_grants_gov_jsonrpc_mcp_adapter():
    grid = json.loads((ROOT / "config" / "directory_grid.json").read_text(encoding="utf-8"))

    init_resp = handle_jsonrpc_request(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        ROOT,
        grid,
    )
    assert init_resp is not None
    assert init_resp["result"]["serverInfo"]["name"] == "ai-startup-funding-and-credits-directory"

    list_resp = handle_jsonrpc_request(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        ROOT,
        grid,
    )
    tool_names = {t["name"] for t in list_resp["result"]["tools"]}
    assert tool_names == {
        "search_directory_programs",
        "search_cached_federal_grants",
        "query_live_grants_gov",
    }

    prog_resp = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "search_directory_programs",
                "arguments": {"query": "cloudflare", "bootstrapped_only": True, "limit": 5},
            },
        },
        ROOT,
        grid,
    )
    assert prog_resp["result"]["isError"] is False
    assert prog_resp["result"]["structuredContent"]["count"] >= 1

    cached_resp = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "search_cached_federal_grants",
                "arguments": {"query": "cybersecurity", "limit": 5},
            },
        },
        ROOT,
        grid,
    )
    assert cached_resp["result"]["structuredContent"]["count"] >= 1

    def fake_live_fetcher(keyword, **kwargs):
        return [
            {
                "id": "999001",
                "opp_number": "NSF-LIVE-01",
                "title": f"Live match for {keyword}",
                "agency": "NSF",
                "status": "posted",
                "url": "https://www.grants.gov/search-results-detail/999001",
                "verified_date": kwargs["verified_date"],
            }
        ]

    live_resp = handle_jsonrpc_request(
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "query_live_grants_gov",
                "arguments": {"keyword": "software verification", "limit": 3},
            },
        },
        ROOT,
        grid,
        live_fetcher=fake_live_fetcher,
    )
    sc = live_resp["result"]["structuredContent"]
    assert sc["count"] == 1
    assert sc["items"][0]["opp_number"] == "NSF-LIVE-01"

    bad_method = handle_jsonrpc_request(
        {"jsonrpc": "2.0", "id": 6, "method": "tools/unknown"},
        ROOT,
        grid,
    )
    assert bad_method["error"]["code"] == -32601


