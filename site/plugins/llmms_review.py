"""Review queue for the automated catalogue: GET /review shows open items, POST /review/decide records a decision.

Decisions go to a small separate, writable review.sqlite. The catalogue databases stay
read-only. The next pipeline build reads review.sqlite and applies every decision, so a
question is never asked twice.

Safety:
  * POST only, with Datasette's CSRF token. asgi-csrf skips its check when a request has no
    cookies (a cross-site form POST arrives that way), so _same_site() checks again here:
    the ds_csrftoken cookie must be present and match the form token, and Sec-Fetch-Site / Origin
    must not name another site.
  * Only clients on this machine (127.0.0.1 / ::1). The site binds 127.0.0.1 and is reached
    through an SSH tunnel, so remote visitors cannot reach it anyway; this is a second lock.
  * The item must exist in the current release's review_queue, and the choice must be approve/reject/undo.

Config (metadata.yml, plugins: llmms-review:): review_db (default data/review.sqlite, or $LLMMS_REVIEW_DB),
database (default automated_catalog).
"""
import asyncio
import hmac
import json
import os
import sqlite3
from datetime import datetime, timezone

from datasette import hookimpl
from datasette.utils.asgi import Response

LOCAL = {"127.0.0.1", "::1", "localhost"}  # the VM itself (and SSH tunnels opened by its user); VPN visitors arrive with their own IP and get read-only
SCHEMA = """CREATE TABLE IF NOT EXISTS decisions (
  item_key TEXT PRIMARY KEY, kind TEXT NOT NULL, decision TEXT NOT NULL,
  choice TEXT NOT NULL CHECK (choice IN ('approve','reject')), payload_json TEXT, note TEXT,
  decided_at TEXT NOT NULL, decided_via TEXT NOT NULL)"""
KIND_LABEL = {
    "model_match": "Same model?", "system_borderline": "System or model?", "benchmark_label": "New benchmark",
    "score_jump": "Score jump", "held_pull": "Held pull", "source_red": "Broken source",
}


def _cfg(datasette):
    c = datasette.plugin_config("llmms-review") or {}
    return {"review_db": os.environ.get("LLMMS_REVIEW_DB") or c.get("review_db", "data/review.sqlite"),
            "database": c.get("database", "automated_catalog")}


def _local(request) -> bool:
    client = request.scope.get("client") or ("",)
    return client[0] in LOCAL


def _same_site(request, form) -> bool:
    cookie = request.cookies.get("ds_csrftoken") or ""
    token = form.get("csrftoken") or ""
    if not cookie or not token or not hmac.compare_digest(cookie, token):
        return False
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site and fetch_site not in ("same-origin", "none"):
        return False
    origin = request.headers.get("origin")
    if origin and origin != "null" and origin.split("://", 1)[-1] != request.headers.get("host", ""):
        return False
    return origin != "null"


def _decisions(path):
    if not os.path.exists(path):
        return {}
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        return {r["item_key"]: dict(r) for r in con.execute("SELECT * FROM decisions")}
    except sqlite3.Error:
        return {}
    finally:
        con.close()


def _write(path, row):
    con = sqlite3.connect(path)
    con.execute(SCHEMA)
    con.execute("INSERT OR REPLACE INTO decisions VALUES (?,?,?,?,?,?,?,?)", row)
    con.commit()
    con.close()


def _undo(path, key):
    con = sqlite3.connect(path)
    con.execute(SCHEMA)
    con.execute("DELETE FROM decisions WHERE item_key = ?", (key,))
    con.commit()
    con.close()


async def review_page(datasette, request):
    if not _local(request):
        return Response.text("Not found", status=404)
    cfg = _cfg(datasette)
    ctx = {"can_decide": True, "available": cfg["database"] in datasette.databases, "kind_label": KIND_LABEL, "items": [], "pending": [],
           "kinds": [], "kind": request.args.get("kind") or "", "release": None, "db": cfg["database"]}
    if ctx["available"]:
        db = datasette.get_database(cfg["database"])
        done = await asyncio.to_thread(_decisions, cfg["review_db"])
        rows = (await db.execute("SELECT * FROM review_queue ORDER BY kind, score DESC, item_key")).rows
        rel = (await db.execute("SELECT release_id, built_at FROM releases ORDER BY built_at DESC LIMIT 1")).rows
        ctx["release"] = dict(rel[0]) if rel else None
        counts = {}
        for r in rows:
            r = dict(r)
            r["evidence"] = json.loads(r["evidence_json"] or "{}")
            r["proposal"] = json.loads(r["proposal_json"]) if r["proposal_json"] else None
            if r["item_key"] in done:
                ctx["pending"].append(r | {"decided": done[r["item_key"]]})
                continue
            counts[r["kind"]] = counts.get(r["kind"], 0) + 1
            if not ctx["kind"] or r["kind"] == ctx["kind"]:
                ctx["items"].append(r)
        ctx["kinds"] = sorted(counts.items())
        ctx["open_total"] = sum(counts.values())
    return Response.html(await datasette.render_template("review.html", ctx, request=request))


async def review_decide(datasette, request):
    if request.method != "POST":
        return Response.text("POST only", status=405)
    if not _local(request):
        return Response.text("The review queue is only available on the private site.", status=403)
    cfg = _cfg(datasette)
    form = await request.post_vars()
    if not _same_site(request, form):
        return Response.text("Request refused: missing or wrong CSRF token, or sent from another site.", status=403)
    key, choice, note = form.get("item_key", ""), form.get("choice", ""), (form.get("note") or "").strip()[:500]
    back = "/review" + (f"?kind={form['kind']}" if form.get("kind") else "")
    if choice not in ("approve", "reject", "undo") or not key:
        return Response.text("bad request", status=400)
    if choice == "undo":
        await asyncio.to_thread(_undo, cfg["review_db"], key)
        datasette.add_message(request, f"Decision on {key} removed.", datasette.INFO)
        return Response.redirect(back)
    if cfg["database"] not in datasette.databases:
        return Response.text("automated catalogue not loaded", status=503)
    db = datasette.get_database(cfg["database"])
    rows = (await db.execute("SELECT kind, approve_means, reject_means, proposal_json FROM review_queue WHERE item_key = ?", [key])).rows
    if not rows:
        return Response.text("unknown review item", status=404)
    kind, approve, reject, proposal = rows[0]
    decision = approve if choice == "approve" else reject
    row = (key, kind, decision, choice, proposal if (choice == "approve" and proposal) else None,
           note or None, datetime.now(timezone.utc).isoformat(timespec="seconds"), "site")
    await asyncio.to_thread(_write, cfg["review_db"], row)
    datasette.add_message(request, f"Recorded: {decision}. The next build applies it.", datasette.INFO)
    return Response.redirect(back)


@hookimpl
def register_routes():
    return [(r"^/review$", review_page), (r"^/review/decide$", review_decide)]


@hookimpl
def extra_template_vars(datasette):
    return {"automated_db": _cfg(datasette)["database"],
            "automated_ok": _cfg(datasette)["database"] in datasette.databases}
