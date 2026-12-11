import json
import re

import pytest
import yaml
from conftest import ROOT

from llmcat import fetch, parsers
from llmcat.config import load_registry
from llmcat.http import FetchError, PoliteClient

REG = load_registry(ROOT / "sources.yaml")
SRC = {s["id"]: s for s in REG["sources"]}


class FakeResp:
    def __init__(self, status, body=b"", headers=None, url=""):
        self.status_code, self._body, self.headers, self.url = status, body, headers or {}, url

    def iter_content(self, n):
        yield self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeSession:
    def __init__(self, routes):
        self.routes, self.calls, self.headers = routes, [], {}

    def get(self, url, headers=None, stream=True, timeout=None):
        self.calls.append((url, dict(headers or {}), dict(self.headers)))
        r = self.routes[url]
        if isinstance(r, list):
            r = r.pop(0)
        if isinstance(r, Exception):
            raise r
        return FakeResp(r[0], r[1], url=url)


def client(routes):
    sleeps = []
    c = PoliteClient(REG["user_agent"], session=FakeSession(routes), sleep=sleeps.append, min_interval_s=0)
    return c, sleeps


def test_user_agent_names_the_project_and_nothing_personal():
    ua = REG["user_agent"]
    assert "LLMMS-Catalogue-Bot" in ua and "dmsl.cs.ucy.ac.cy" in ua
    assert not re.search(r"[\w.]+@[\w.]+", ua)


def test_robots_disallow_is_respected():
    c, _ = client({"https://x.org/robots.txt": (200, b"User-agent: *\nDisallow: /private\n"),
                   "https://x.org/public.csv": (200, b"a,b\n")})
    assert c.get("https://x.org/public.csv").body == b"a,b\n"
    with pytest.raises(FetchError, match="robots.txt disallows"):
        c.get("https://x.org/private/data.csv")


def test_missing_robots_allows_and_unreachable_robots_blocks():
    c, _ = client({"https://a.org/robots.txt": (404, b""), "https://a.org/f": (200, b"ok")})
    assert c.get("https://a.org/f").status == 200
    import requests
    c, _ = client({"https://b.org/robots.txt": requests.ConnectionError("down")})
    with pytest.raises(FetchError, match="robots.txt unreachable"):
        c.get("https://b.org/f")


def test_retries_with_backoff_then_success():
    c, sleeps = client({"https://r.org/robots.txt": (404, b""),
                        "https://r.org/f": [(503, b""), (502, b""), (200, b"done")]})
    r = c.get("https://r.org/f")
    assert r.body == b"done" and r.attempts == 3
    assert sleeps == [2, 4]  # exponential backoff


def test_gives_up_after_retries():
    c, _ = client({"https://r.org/robots.txt": (404, b""), "https://r.org/f": [(503, b"")] * 3})
    with pytest.raises(FetchError, match="HTTP 503"):
        c.get("https://r.org/f")


KEYED = {"id": "demo", "method": "api", "parser": "demo", "key_env": ["DEMO_API_KEY", "DEMO_KEY"],
         "fetch": {"http": {"urls": {"data": "https://demo.org/api"}, "key_header": "x-api-key"}}}


def test_api_key_is_sent_but_never_recorded(monkeypatch):
    monkeypatch.setenv("DEMO_API_KEY", "secret-123")
    c, _ = client({"https://demo.org/robots.txt": (404, b""), "https://demo.org/api": (200, b"{}")})
    res = fetch.fetch_source(KEYED, c, ROOT)
    assert c.session.calls[-1][1]["x-api-key"] == "secret-123"
    assert "secret-123" not in json.dumps(res.requests)


def test_api_key_can_come_from_the_second_variable_name(monkeypatch):
    monkeypatch.delenv("DEMO_API_KEY", raising=False)
    monkeypatch.setenv("DEMO_KEY", "secret-456")
    assert fetch._key(KEYED) == "secret-456"


def test_keyed_source_without_key_is_disabled(monkeypatch):
    monkeypatch.delenv("DEMO_API_KEY", raising=False)
    monkeypatch.delenv("DEMO_KEY", raising=False)
    with pytest.raises(fetch.SourceDisabled):
        fetch.fetch_source(KEYED, None, ROOT)


def test_registry_has_no_keys_and_every_source_is_complete():
    text = (ROOT / "sources.yaml").read_text()
    assert not re.search(r"(api[_-]?key|token|secret)\s*:\s*\S{8,}", text, re.I)
    methods = {s["method"] for s in REG["sources"]}
    assert methods <= {"file", "api", "browser", "scrape"} and {"file", "api", "browser", "scrape"} <= methods
    for s in REG["sources"]:  # every source says how it is obtained, for the site's source map
        assert s.get("how"), s["id"]
    assert any(s.get("status_override") == "archived" for s in REG["sources"])
    for s in REG["sources"]:
        assert s["parser"] in parsers.PARSERS


# ------------------------------------------------------------------ parsers on small real-shaped inputs

def test_bfcl_parser_protocol_hub_and_percent():
    csv = ("Rank,Overall Acc,Model,Model Link,Total Cost ($),Live Acc,Organization,License\n"
           "1,77.47%,Claude-Opus-4-5-20251101 (FC),https://www.anthropic.com/x,86.55,79.79%,Anthropic,Proprietary\n"
           "2,50.00%,Qwen3-8B (Prompt),https://huggingface.co/Qwen/Qwen3-8B,N/A,N/A,Qwen,apache-2.0\n").encode()
    r = parsers.parse(SRC["bfcl"], {"data.csv": csv}, {"note": "data = 2025-12-16/score/data_overall.csv"})
    a, b = r.rows
    assert (a.name, a.protocol, a.scores["Overall Acc"]) == ("Claude-Opus-4-5-20251101", "fc", 77.47)
    assert (b.hub_id, b.protocol, b.scores["Total Cost ($)"], b.scores["Live Acc"]) == ("Qwen/Qwen3-8B", "prompt", None, None)
    assert r.axes["Overall Acc"].primary and r.axes["Overall Acc"].release == "2025-12-16"
    assert r.axes["Total Cost ($)"].higher_is_better is False and not r.axes["Total Cost ($)"].primary


def test_lmarena_parser_style_control_is_primary():
    data = json.dumps({"full": {"m1": {"rating": 1400.5}}, "coding": {"m1": {"rating": 1390}}}).encode()
    r = parsers.parse(SRC["lmarena"], {"text.json": data, "text_style_control.json": data}, {})
    prim = [k for k, a in r.axes.items() if a.primary]
    assert prim == ["elo_style_control/full"]
    assert r.axes["elo/full"].axis_class == "alternate_scoring"
    assert {x.raw_ref for x in r.rows} == {"text.json:m1", "text_style_control.json:m1"}


def test_livebench_category_average_needs_every_task():
    cats = json.dumps({"Mathematics": ["a", "b"], "IF": ["c"]}).encode()
    table = b"model,a,b,c\nm1,10,20,30\nm2,10,,30\n"
    r = parsers.parse(SRC["livebench"], {"table.csv": table, "categories.json": cats}, {"revision": "2026_06_25"})
    m1, m2 = r.rows
    assert m1.scores["livebench_mathematics/average"] == 15 and m1.scores["livebench/global_average"] == 22.5
    assert m2.scores["livebench_mathematics/average"] is None and m2.scores["livebench/global_average"] is None
    assert r.axes["livebench_instruction_following/average"].primary
    assert r.axes["livebench/global_average"].axis_class == "derived"
    assert r.axes["livebench_mathematics/a"].release == "2026-06-25"


def test_swebench_entries_are_systems_named_with_their_agent():
    data = json.dumps({"leaderboards": [{"name": "Verified", "results": [
        {"name": "Gemini 3 Flash", "agent": "mini-SWE-agent", "resolved": 70.0, "date": "2026-01-01",
         "tags": ["Model: gemini-3-flash"], "per_instance_details": {"x": 1}}]}]}).encode()
    r = parsers.parse(SRC["swebench"], {"leaderboards.json": data}, {})
    (row,) = r.rows
    assert row.is_system and row.name == "mini-SWE-agent + Gemini 3 Flash" and row.base_model == "gemini-3-flash"
    assert row.raw["per_instance_details"].startswith("(omitted")


def test_open_llm_v2_precision_is_a_variant():
    page = {"rows": [{"row_idx": 0, "row": {"fullname": "org/m", "Precision": "bfloat16", "#Params (B)": 8.0,
                                            "IFEval Raw": 0.74, "BBH Raw": 0.5, "MATH Lvl 5 Raw": 0.1, "GPQA Raw": 0.3,
                                            "MUSR Raw": 0.4, "MMLU-PRO Raw": 0.35}},
                     {"row_idx": 1, "row": {"fullname": "org/m", "Precision": "float16", "IFEval Raw": 0.48}}],
            "num_rows_total": 2}
    r = parsers.parse(SRC["open_llm_v2"], {"rows_0000.json": json.dumps(page).encode()}, {})
    assert [(x.variant, x.scores["IFEval Raw"]) for x in r.rows] == [("bf16", 0.74), ("fp16", 0.48)]


def test_aider_parser_reads_yaml_dates():
    y = yaml.safe_dump([{"dirname": "d", "model": "o3 (high)", "edit_format": "diff", "pass_rate_2": 79.6, "date": "2025-04-16"}]).encode()
    r = parsers.parse(SRC["aider"], {"polyglot.yml": y}, {})
    (row,) = r.rows
    assert (row.name, row.protocol, row.run_date, row.scores["pass_rate_2"]) == ("o3 (high)", "diff", "2025-04-16", 79.6)


def test_num_never_turns_missing_into_zero():
    for v in (None, "", "N/A", "-", float("nan"), "abc"):
        assert parsers.num(v) is None
    assert parsers.num("0%") == 0.0 and parsers.num("1,234.5") == 1234.5


def test_livebench_2_skips_non_category_keys():
    # LiveBench 2.0 (seen 5 Nov 2026): one column per category, plus "_overall_weights"
    cats = json.dumps({"Long Agentic": ["long_agentic"], "Reasoning": ["reasoning"],
                       "_overall_weights": {"Long Agentic": 2.0}}).encode()
    table = b"model,long_agentic,reasoning\nm1,70.0,90.0\n"
    r = parsers.parse(SRC["livebench"], {"table.csv": table, "categories.json": cats}, {"revision": "2026_10_25"})
    (m1,) = r.rows
    assert not r.errors
    assert not any("overall_weights" in k for k in r.axes)
    assert m1.scores["livebench_long_agentic/average"] == 70.0 and m1.scores["livebench/global_average"] == 80.0
    assert r.axes["livebench_reasoning/average"].release == "2026-10-25"


def test_hf_rows_waits_out_a_rate_limit():
    base = "https://datasets-server.huggingface.co/rows?dataset=d&config=default&split=train"
    page = lambda rows, total: (200, json.dumps({"rows": rows, "num_rows_total": total}).encode())
    c, sleeps = client({"https://datasets-server.huggingface.co/robots.txt": (404, b""),
                        f"{base}&offset=0&length=1": [page([{"row_idx": 0, "row": {}}], 2)],
                        f"{base}&offset=1&length=1": [(429, b""), (429, b""), (429, b""), (429, b""),
                                                      page([{"row_idx": 1, "row": {}}], 2)]})
    res = fetch._fetch_hf_rows({"dataset": "d", "config": "default", "split": "train", "page_size": 1,
                                "rate_limit_wait_s": 60}, c)
    assert len(res.files) == 2 and 60 in sleeps
