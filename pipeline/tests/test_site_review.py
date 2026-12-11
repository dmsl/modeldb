"""The site's review plugin: CSRF, local clients only, decisions land in review.sqlite and the next build applies them."""
import asyncio
import os
import re
import shutil
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from conftest import NOW, ROOT, aider_yml, bfcl_csv, db, run

datasette_app = pytest.importorskip("datasette.app")
# The site sits next to the code (../site), or set LLMMS_SITE_DIR
SITE = Path(os.environ.get("LLMMS_SITE_DIR", ROOT.parent / "site"))
if not (SITE / "plugins" / "llmms_review.py").exists():
    pytest.skip(f"review plugin not found in {SITE}", allow_module_level=True)


def _site(env, tmp_path):
    env.answers["bfcl"] = ({"data.csv": bfcl_csv([("o3-2025-04-16 (FC)", "70%", "", "60%", "OpenAI"),
                                                  ("M2 (FC)", "50%", "", "40%", "O2")])}, "data = 2026-11-01/score/data_overall.csv")
    env.answers["aider"] = ({"polyglot.yml": aider_yml([("o3", "diff", 50.0, "2025-01-01")])}, None)
    env.answers["swebench"] = env.swe([{"name": "A + B", "resolved": 50.0, "date": "2026-01-01"}])
    run(env)
    dbfile = tmp_path / "automated_catalog.sqlite"
    shutil.copy(env.paths.current.resolve(), dbfile)
    ds = datasette_app.Datasette([str(dbfile)], plugins_dir=str(SITE / "plugins"), template_dir=str(SITE / "templates"),
                                 metadata={"plugins": {"llmms-review": {"review_db": str(env.paths.review_db),
                                                                         "database": "automated_catalog"}}})
    return ds


def _client(ds, ip="127.0.0.1"):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=ds.app(), client=(ip, 5000)), base_url="http://localhost")


async def _flow(ds, env):
    async with _client(ds) as c:
        page = await c.get("/review")
        assert page.status_code == 200 and "Review queue" in page.text
        token = re.search(r'name="csrftoken" value="([^"]+)"', page.text).group(1)
        key = re.search(r'name="item_key" value="(model_match:[^"]+)"', page.text).group(1)
        # no token -> refused by Datasette's CSRF protection
        r = await c.post("/review/decide", data={"item_key": key, "choice": "approve"})
        assert r.status_code == 403
        # with the token -> recorded, redirect back
        r = await c.post("/review/decide", data={"item_key": key, "choice": "approve", "csrftoken": token, "note": "same"})
        assert r.status_code == 302
        # unknown items and bad choices are refused
        r = await c.post("/review/decide", data={"item_key": "model_match:x|y", "choice": "approve", "csrftoken": token})
        assert r.status_code == 404
        r = await c.post("/review/decide", data={"item_key": key, "choice": "delete-all", "csrftoken": token})
        assert r.status_code == 400
    async with _client(ds, ip="10.9.8.7") as c:
        assert (await c.get("/review")).status_code == 404  # hidden from non-local clients
    return key


def test_review_round_trip(env, tmp_path):
    ds = _site(env, tmp_path)
    key = asyncio.run(_flow(ds, env))
    d = db(env.paths.review_db).execute("SELECT decision, choice, note, decided_via FROM decisions WHERE item_key=?", (key,)).fetchone()
    assert tuple(d) == ("merge", "approve", "same", "site")
    run(env, no_fetch=True, now=NOW + timedelta(hours=1))
    c = db(env.paths.current)
    assert c.execute("SELECT COUNT(*) FROM review_queue WHERE item_key=?", (key,)).fetchone()[0] == 0
    assert c.execute("SELECT COUNT(DISTINCT model_id) FROM model_aliases WHERE raw_name IN ('o3', 'o3-2025-04-16')").fetchone()[0] == 1
