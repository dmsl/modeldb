"""The browser path: a real headless Chromium opens a page that loads its data in the background.

The page here is a tiny local copy of how livebench.ai works (it fetches table_<date>.csv and
categories_<date>.json from JavaScript). Skipped when Playwright or Chromium is not installed.
"""
import http.server
import threading
from functools import partial

import pytest
from conftest import ROOT

from llmcat import parsers
from llmcat.browser import fetch_page
from llmcat.config import load_registry
from llmcat.http import FetchError, PoliteClient

pw = pytest.importorskip("playwright.sync_api")

PAGE = """<!doctype html><html><body><div id="t">loading</div><script>
const date = "2026_01_08";
fetch("/table_" + date + ".csv").then(r => r.text()).then(t => {
  fetch("/categories_" + date + ".json").then(r => r.json()).then(c => {
    document.getElementById("t").textContent = t.split("\\n").length + " rows"; });});
</script></body></html>"""


@pytest.fixture
def site(tmp_path):
    (tmp_path / "index.html").write_text(PAGE)
    (tmp_path / "table_2026_01_08.csv").write_text("model,a,b\nm1,10,20\nm2,30,40\n")
    (tmp_path / "categories_2026_01_08.json").write_text('{"Mathematics": ["a", "b"]}')
    (tmp_path / "robots.txt").write_text("User-agent: *\nDisallow:\n")
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _chromium_ok():
    try:
        with pw.sync_playwright() as p:
            p.chromium.launch().close()
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _chromium_ok(), reason="Chromium for Playwright not installed")
def test_browser_keeps_the_background_files(site):
    reg = load_registry(ROOT / "sources.yaml")
    src = {s["id"]: s for s in reg["sources"]}["livebench"]
    client = PoliteClient(reg["user_agent"], min_interval_s=0)
    res = fetch_page(src | {"fetch": src["fetch"] | {"wait_ms": 15000}}, client, page_url=site + "/")
    assert set(res.files) == {"table.csv", "categories.json"}
    assert res.revision == "2026_01_08" and res.upstream_date == "2026-01-08"
    assert any(r.get("kind") == "background" for r in res.requests)
    parsed = parsers.parse(src, res.files, {"revision": res.revision})
    assert parsed.row_count == 2 and parsed.rows[0].scores["livebench_mathematics/average"] == 15


@pytest.mark.skipif(not _chromium_ok(), reason="Chromium for Playwright not installed")
def test_browser_respects_robots(site, tmp_path):
    (tmp_path / "robots.txt").write_text("User-agent: *\nDisallow: /\n")
    reg = load_registry(ROOT / "sources.yaml")
    src = {s["id"]: s for s in reg["sources"]}["livebench"]
    with pytest.raises(FetchError, match="robots.txt disallows"):
        fetch_page(src, PoliteClient(reg["user_agent"], min_interval_s=0), page_url=site + "/")


PAGE_V2 = """<!doctype html><html><body><div id="t">loading</div><script>
fetch("/data/20261025/categories.json?v=1").then(r => r.json()).then(c => {
  fetch("/data/20261025/table.csv?v=1").then(r => r.text()).then(t => {
    document.getElementById("t").textContent = "ok"; });});
</script></body></html>"""


@pytest.mark.skipif(not _chromium_ok(), reason="Chromium for Playwright not installed")
def test_browser_reads_livebench_2_paths(site, tmp_path):
    # LiveBench 2.0 (seen 5 Nov 2026) loads data/<yyyymmdd>/table.csv instead of table_<date>.csv
    (tmp_path / "index.html").write_text(PAGE_V2)
    (tmp_path / "data" / "20261025").mkdir(parents=True)
    (tmp_path / "data" / "20261025" / "table.csv").write_text("model,reasoning\nm1,90\nm2,80\n")
    (tmp_path / "data" / "20261025" / "categories.json").write_text(
        '{"Reasoning": ["reasoning"], "_overall_weights": {"Reasoning": 1.0}}')
    reg = load_registry(ROOT / "sources.yaml")
    src = {s["id"]: s for s in reg["sources"]}["livebench"]
    client = PoliteClient(reg["user_agent"], min_interval_s=0)
    res = fetch_page(src | {"fetch": src["fetch"] | {"wait_ms": 15000}}, client, page_url=site + "/")
    assert res.revision == "2026_10_25" and res.upstream_date == "2026-10-25"
    parsed = parsers.parse(src, res.files, {"revision": res.revision})
    assert parsed.row_count == 2 and parsed.rows[0].scores["livebench_reasoning/average"] == 90
