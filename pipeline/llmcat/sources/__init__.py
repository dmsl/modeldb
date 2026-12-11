"""One module per source. Each module has:

  parse(files, src, ctx) -> ParseResult   reads the raw snapshot files of one pull
  fetch(src, client, cache) -> FetchResult (optional) when the generic fetchers in fetch.py do not fit
  METHOD and HOW                           how the data is obtained, shown on the site's source map

The registry (sources.yaml) names the module in `parser:`. Methods:
  file     a data file published by the source (GitHub, Hugging Face, a bucket, a zip)
  api      a JSON API (keyed sources never run on the lab VM)
  browser  scraped: a headless browser opens the page and keeps the data files it loads
  scrape   scraped: a page or README meant for people is downloaded and its table is parsed
"""
from __future__ import annotations

import importlib
import pkgutil

MODULES = {}
for _m in pkgutil.iter_modules(__path__):
    if not _m.name.startswith("_"):
        MODULES[_m.name] = importlib.import_module(f"{__name__}.{_m.name}")

PARSERS = {name: mod.parse for name, mod in MODULES.items()}
FETCHERS = {name: mod.fetch for name, mod in MODULES.items() if hasattr(mod, "fetch")}
