"""A polite HTTP client: robots.txt, per-host spacing, timeouts, retries with backoff.

The User-Agent names the project and a lab page; it contains nothing personal.
"""
from __future__ import annotations

import time
import urllib.robotparser
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import requests

RETRY_STATUS = {429, 500, 502, 503, 504}


class FetchError(Exception):
    def __init__(self, message: str, status: int | None = None, attempts: int = 0):
        super().__init__(message)
        self.status = status
        self.attempts = attempts


@dataclass
class Response:
    url: str
    final_url: str
    status: int
    body: bytes
    headers: dict
    duration_s: float
    attempts: int


@dataclass
class PoliteClient:
    user_agent: str
    connect_timeout_s: float = 15
    read_timeout_s: float = 90
    retries: int = 3
    min_interval_s: float = 2
    max_bytes: int = 200_000_000
    backoff_base_s: float = 2
    sleep: callable = time.sleep
    _last_hit: dict = field(default_factory=dict)
    _robots: dict = field(default_factory=dict)
    session: requests.Session = None

    def __post_init__(self):
        if self.session is None:
            self.session = requests.Session()
        self.session.headers["User-Agent"] = self.user_agent

    # ---- robots.txt
    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        host = f"{parts.scheme}://{parts.netloc}"
        if host not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self._get_raw(host + "/robots.txt", retries=2)
            except FetchError as e:
                # Unreachable robots.txt (network error or 5xx): do not crawl.
                raise FetchError(f"robots.txt unreachable for {parts.netloc}: {e}", e.status, e.attempts) from None
            if r.status >= 400:
                rp.parse([])  # no robots.txt (4xx): everything allowed
            else:
                rp.parse(r.body.decode("utf-8", "replace").splitlines())
            self._robots[host] = rp
        return self._robots[host].can_fetch(self.user_agent, url)

    # ---- spacing between requests to one host
    def _wait_turn(self, url: str) -> None:
        host = urlsplit(url).netloc
        last = self._last_hit.get(host)
        if last is not None:
            gap = time.monotonic() - last
            if gap < self.min_interval_s:
                self.sleep(self.min_interval_s - gap)
        self._last_hit[host] = time.monotonic()

    def _get_raw(self, url: str, headers: dict | None = None, retries: int | None = None) -> Response:
        retries = self.retries if retries is None else retries
        last_err = None
        for attempt in range(1, retries + 1):
            self._wait_turn(url)
            t0 = time.monotonic()
            try:
                with self.session.get(url, headers=headers or {}, stream=True,
                                      timeout=(self.connect_timeout_s, self.read_timeout_s)) as r:
                    chunks, size = [], 0
                    for chunk in r.iter_content(65536):
                        size += len(chunk)
                        if size > self.max_bytes:
                            raise FetchError(f"body larger than {self.max_bytes} bytes", r.status_code, attempt)
                        chunks.append(chunk)
                    body = b"".join(chunks)
                    resp = Response(url, r.url, r.status_code, body, dict(r.headers), time.monotonic() - t0, attempt)
                if resp.status in RETRY_STATUS and attempt < retries:
                    wait = self.backoff_base_s * 2 ** (attempt - 1)
                    ra = resp.headers.get("Retry-After")
                    if ra and ra.isdigit():
                        wait = max(wait, min(int(ra), 300))
                    last_err = FetchError(f"HTTP {resp.status}", resp.status, attempt)
                    self.sleep(wait)
                    continue
                return resp
            except FetchError:
                raise
            except requests.RequestException as e:
                last_err = FetchError(f"{type(e).__name__}: {_short(e)}", None, attempt)
                if attempt < retries:
                    self.sleep(self.backoff_base_s * 2 ** (attempt - 1))
        raise last_err

    def get(self, url: str, headers: dict | None = None, check_robots: bool = True) -> Response:
        if check_robots and not self.allowed(url):
            raise FetchError(f"robots.txt disallows {url}")
        resp = self._get_raw(url, headers=headers)
        if resp.status != 200:
            raise FetchError(f"HTTP {resp.status} for {url}", resp.status, resp.attempts)
        return resp


def _short(e: Exception) -> str:
    s = str(e)
    if "Tunnel connection failed: 403" in s or "403 Forbidden" in s:
        return "proxy refused the connection (403); host not allowed by this network"
    return s[:300]


def client_from_registry(reg: dict) -> PoliteClient:
    d = reg.get("defaults", {})
    return PoliteClient(
        user_agent=reg["user_agent"],
        connect_timeout_s=d.get("connect_timeout_s", 15),
        read_timeout_s=d.get("read_timeout_s", 90),
        retries=d.get("retries", 3),
        min_interval_s=d.get("min_interval_s", 2),
        max_bytes=d.get("max_bytes", 200_000_000),
    )
