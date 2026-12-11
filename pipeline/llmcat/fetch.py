"""Fetch one source according to its registry entry.

Returns a FetchResult with the raw bodies and a record of every HTTP request.
Methods:
  file    + fetch.github  : files in a public GitHub repo, pinned to the branch head commit
  file    + fetch.http    : one or more plain URLs
  api     + fetch.hf_rows : the Hugging Face datasets-server /rows API, paged
  api     + fetch.http    : a JSON API; keyed sources send the key from the environment
  browser + fetch.page    : headless Chromium; keeps the files the page loads (llmcat/browser.py)
  file    + fetch.hf_files: files in a Hugging Face dataset or Space, pinned to its commit sha
  any     + fetch.custom  : the source module's own fetch() (llmcat/sources/<parser>.py)
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import gitres
from .http import FetchError, PoliteClient


@dataclass
class FetchResult:
    files: dict[str, bytes]
    requests: list[dict] = field(default_factory=list)
    revision: str | None = None
    upstream_date: str | None = None
    url: str | None = None
    note: str | None = None


class SourceDisabled(Exception):
    pass


def _req_record(r) -> dict:
    return {"url": r.url, "final_url": r.final_url, "status": r.status, "bytes": len(r.body),
            "duration_s": round(r.duration_s, 3), "attempts": r.attempts,
            "content_type": r.headers.get("Content-Type"), "last_modified": r.headers.get("Last-Modified")}


def _key(src: dict) -> str | None:
    """The API key from the first set variable named in key_env (a name or a list of names)."""
    names = src.get("key_env")
    for n in ([names] if isinstance(names, str) else names or []):
        if os.environ.get(n):
            return os.environ[n]
    return None


def fetch_source(src: dict, client: PoliteClient, cache: Path) -> FetchResult:
    f = src["fetch"]
    if src.get("key_env") and not _key(src):
        raise SourceDisabled(f"needs an API key in ${src['key_env']} (not set)")
    if src["method"] == "browser":
        from .browser import fetch_page
        return fetch_page(src, client)
    from .sources import FETCHERS
    if src["parser"] in FETCHERS and "custom" in f:
        return FETCHERS[src["parser"]](src, client, cache)
    if "hf_files" in f:
        return _fetch_hf_files(f["hf_files"], client)
    if "github" in f:
        return _fetch_github(f["github"], client, cache)
    if "hf_rows" in f:
        return _fetch_hf_rows(f["hf_rows"], client)
    if "http" in f:
        return _fetch_http(src, f["http"], client)
    raise ValueError(f"source {src['id']}: no fetch method configured")


def _fetch_github(g: dict, client: PoliteClient, cache: Path) -> FetchResult:
    repo, branch = g["repo"], g["branch"]
    t0 = time.monotonic()
    try:
        if "latest" in g:
            sha, date, files = gitres.tree(repo, branch, cache)
            wanted = {"data": gitres.latest_matching(files, g["latest"])}
        else:
            sha, date, files = gitres.tree(repo, branch, cache)
            wanted = dict(g["files"])
            missing = [p for p in wanted.values() if p not in files]
            if missing:
                raise FetchError(f"file(s) no longer in {repo}@{branch}: {', '.join(missing)}")
    except gitres.GitError as e:
        raise FetchError(f"git: {e}") from None
    git_rec = {"url": f"git+https://github.com/{repo}#{branch}", "status": "ok", "commit": sha,
               "commit_date": date, "duration_s": round(time.monotonic() - t0, 3)}
    out = FetchResult(files={}, requests=[git_rec], revision=sha, upstream_date=date)
    for name, path in wanted.items():
        url = gitres.raw_url(repo, sha, path)
        r = client.get(url)
        out.requests.append(_req_record(r) | {"path": path})
        out.files[name + _ext(path)] = r.body
    out.url = out.requests[1]["url"]
    out.note = "; ".join(f"{n} = {p}" for n, p in wanted.items())
    return out


def _ext(path: str) -> str:
    base = path.rsplit("/", 1)[-1]
    return "." + base.rsplit(".", 1)[-1] if "." in base else ""


def _fetch_http(src: dict, h: dict, client: PoliteClient) -> FetchResult:
    headers = {}
    if src.get("key_env"):
        headers[h.get("key_header", "Authorization")] = _key(src)
    urls = h.get("urls") or {"data": h["url"]}
    out = FetchResult(files={})
    for name, url in urls.items():
        r = client.get(url, headers=headers)
        out.requests.append(_req_record(r))  # headers we sent (the key) are never recorded
        out.files[name + _ext(url.split("?")[0])] = r.body
    out.url = out.requests[0]["url"]
    return out


def _fetch_hf_files(h: dict, client: PoliteClient) -> FetchResult:
    """Files from a Hugging Face dataset or Space, pinned to the repo's current commit.

    h: {repo: owner/name, type: datasets|spaces, files: {name: path}}
    """
    kind, repo = h.get("type", "datasets"), h["repo"]
    r = client.get(f"https://huggingface.co/api/{kind}/{repo}")
    info = json.loads(r.body)
    sha, modified = info.get("sha"), info.get("lastModified")
    if not sha:
        raise FetchError(f"no commit sha for {kind}/{repo}")
    present = {s.get("rfilename") for s in info.get("siblings") or []}
    missing = [p for p in h["files"].values() if present and p not in present]
    if missing:
        raise FetchError(f"file(s) no longer in {kind}/{repo}: {', '.join(missing)}")
    out = FetchResult(files={}, requests=[_req_record(r)], revision=sha, upstream_date=modified,
                      url=f"https://huggingface.co/{kind}/{repo}")
    prefix = "" if kind == "models" else kind + "/"
    for name, path in h["files"].items():
        rr = client.get(f"https://huggingface.co/{prefix}{repo}/resolve/{sha}/{path}")
        out.requests.append(_req_record(rr) | {"path": path})
        out.files[name + _ext(path)] = rr.body
    out.note = "; ".join(f"{n} = {p}" for n, p in h["files"].items())
    return out


def _get_rate_limited(client: PoliteClient, url: str, h: dict):
    """client.get, but on HTTP 429 wait longer and try again (the rows API limits bursts).

    Seen on the VM, 5 Nov 2026: 429 after about 29 pages. The client's own retries wait seconds;
    the limit needs about a minute.
    """
    waits = int(h.get("rate_limit_retries", 6))
    for attempt in range(waits + 1):
        try:
            return client.get(url)
        except FetchError as e:
            if e.status != 429 or attempt == waits:
                raise
            client.sleep(float(h.get("rate_limit_wait_s", 60)))


def _fetch_hf_rows(h: dict, client: PoliteClient) -> FetchResult:
    """Page through datasets-server /rows. Stored as one JSON file per page."""
    base = "https://datasets-server.huggingface.co/rows"
    size = int(h.get("page_size", 100))
    out = FetchResult(files={})
    offset, total, page = 0, None, 0
    while total is None or offset < total:
        url = f"{base}?dataset={h['dataset']}&config={h['config']}&split={h['split']}&offset={offset}&length={size}"
        r = _get_rate_limited(client, url, h)
        out.requests.append(_req_record(r))
        body = json.loads(r.body)
        total = int(body.get("num_rows_total", 0))
        out.files[f"rows_{page:04d}.json"] = r.body
        n = len(body.get("rows", []))
        if n == 0:
            break
        offset += n
        page += 1
        if page > 1000:
            raise FetchError("more than 1000 pages; refusing")
    out.url = f"https://huggingface.co/datasets/{h['dataset']}"
    out.revision = f"rows total {total}"
    return out
