"""Browser source: open the page in headless Chromium and keep the files it loads.

We do not parse the rendered page. The page fetches its data in the background
(for LiveBench: table_<date>.csv and categories_<date>.json); we record those
responses and store their bodies as the snapshot. robots.txt of the page's host is
checked first. Playwright is only imported here, so other sources do not need it.
"""
from __future__ import annotations

import re
import time

from .http import FetchError, PoliteClient


def _release_key(m: re.Match) -> str:
    """The release date a capture pattern matched, as YYYY_MM_DD.

    Patterns may have several alternatives (LiveBench moved from table_2026_01_08.csv to
    data/20261025/table.csv), so take the first group that holds a date.
    """
    for g in m.groups():
        digits = re.sub(r"\D", "", g or "")
        if len(digits) == 8:
            return f"{digits[:4]}_{digits[4:6]}_{digits[6:]}"
    return ""


def fetch_page(src: dict, client: PoliteClient, page_url: str | None = None):
    from .fetch import FetchResult  # avoid a cycle

    f = src["fetch"]
    page_url = page_url or f["page"]
    if not client.allowed(page_url):
        raise FetchError(f"robots.txt disallows {page_url}")
    try:
        from playwright.sync_api import Error as PwError
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise FetchError("playwright is not installed (pip install playwright; playwright install chromium)") from None

    patterns = {name: re.compile(rx) for name, rx in f["capture"].items()}
    wait_ms = int(f.get("wait_ms", 60000))
    captured: dict[str, tuple[str, bytes, int, str]] = {}
    requests = []
    t0 = time.monotonic()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(user_agent=client.user_agent)
            page = ctx.new_page()

            def on_response(resp):
                for name, rx in patterns.items():
                    m = rx.search(resp.url)
                    if m:
                        try:
                            body = resp.body()
                        except PwError:
                            return
                        key = _release_key(m)
                        # keep the newest dated file if the page loads several
                        prev = captured.get(name)
                        if prev is None or key >= prev[3]:
                            captured[name] = (resp.url, body, resp.status, key)

            page.on("response", on_response)
            resp = page.goto(page_url, wait_until="domcontentloaded", timeout=wait_ms)
            requests.append({"url": page_url, "final_url": page.url, "status": resp.status if resp else None,
                             "duration_s": round(time.monotonic() - t0, 3), "kind": "page"})
            deadline = time.monotonic() + wait_ms / 1000
            while time.monotonic() < deadline and len(captured) < len(patterns):
                page.wait_for_timeout(250)
            try:
                page.wait_for_load_state("networkidle", timeout=5000)
            except PwError:
                pass
            browser.close()
    except PwError as e:
        raise FetchError(f"browser: {str(e).splitlines()[0][:300]}") from None

    missing = [n for n in patterns if n not in captured]
    if missing:
        raise FetchError(f"page did not load: {', '.join(missing)} (patterns {', '.join(f['capture'][n] for n in missing)})")
    files = {}
    for name, (url, body, status, key) in captured.items():
        if status != 200:
            raise FetchError(f"background request {url} returned HTTP {status}", status)
        ext = "." + url.split("?")[0].rsplit(".", 1)[-1]
        files[name + ext] = body
        requests.append({"url": url, "status": status, "bytes": len(body), "kind": "background", "release": key})
    keys = sorted({v[3] for v in captured.values()})
    if len(keys) > 1:
        raise FetchError(f"background files come from different releases: {keys}")
    return FetchResult(files=files, requests=requests, url=page_url, revision=keys[0] if keys else None,
                       upstream_date=keys[0].replace("_", "-") if keys and keys[0] else None)
