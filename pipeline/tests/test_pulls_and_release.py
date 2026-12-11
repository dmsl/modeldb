"""Snapshots, health checks, status colours, releases, review decisions, keyed sources."""
import json
from datetime import timedelta

from conftest import NOW, aider_yml, bfcl_csv, db, run

from llmcat import state
from llmcat.http import FetchError

ROWS = [("M1 (FC)", "70%", "", "60%", "O1"), ("M2 (FC)", "50%", "", "40%", "O2"), ("M3 (FC)", "30%", "", "20%", "O3"),
        ("M4 (FC)", "20%", "", "10%", "O4")]


def base(env, rows=ROWS):
    env.answers["bfcl"] = ({"data.csv": bfcl_csv(rows)}, "data = 2026-11-01/score/data_overall.csv")
    env.answers["aider"] = ({"polyglot.yml": aider_yml([("m1", "diff", 50.0, "2025-01-01"), ("m2", "diff", 30.0, "2025-01-01")])}, None)
    env.answers["swebench"] = env.swe([{"name": "A + B", "resolved": 50.0, "date": "2026-01-01"}])


def status(env, sid):
    return db(env.paths.current).execute("SELECT status, status_reason FROM sources WHERE source_id=?", (sid,)).fetchone()


def scon(env):
    return state.open_state(env.paths.state_db)


def test_snapshot_kept_and_unchanged_pull_skips_parsing(env):
    base(env)
    run(env)
    s = run(env, now=NOW + timedelta(days=8))
    pulls = scon(env).execute("SELECT outcome, snapshot_dir, sha256, same_as_pull_id FROM pulls WHERE source_id='bfcl' ORDER BY pull_id").fetchall()
    assert [p[0] for p in pulls] == ["good", "unchanged"]
    assert pulls[0][2] == pulls[1][2] and pulls[1][3] is not None
    d1, d2 = env.paths.snapshots / pulls[0][1], env.paths.snapshots / pulls[1][1]
    assert d1 != d2 and (d1 / "data.csv").exists() and not (d2 / "data.csv").exists()  # nothing overwritten, no duplicate body
    meta = json.loads((d2 / "meta.json").read_text())
    assert meta["same_as"] == d1.name and meta["sha256"] == pulls[0][2]
    assert [p for p in s["pulls"] if p["source"] == "bfcl"][0]["outcome"] == "unchanged"


def test_row_count_jump_holds_the_pull_and_keeps_old_data(env):
    base(env)
    run(env)
    env.answers["bfcl"] = ({"data.csv": bfcl_csv(ROWS[:2])}, "data = 2026-11-01/score/data_overall.csv")  # 4 -> 2 rows (50%)
    run(env, now=NOW + timedelta(days=8))
    st, why = status(env, "bfcl")
    assert st == "yellow" and "held" in why
    c = db(env.paths.current)
    assert c.execute("SELECT COUNT(DISTINCT variant_id) FROM observations WHERE axis_id LIKE 'bfcl%Overall%'").fetchone()[0] == 4
    item = c.execute("SELECT item_key, approve_means FROM review_queue WHERE kind='held_pull'").fetchone()
    assert item and item[1] == "accept_pull"
    # a person accepts it: the next build uses the new pull
    state.record_decision(env.paths.review_db, item[0], "held_pull", "approve", "accept_pull", None, None, "x", "test")
    run(env, no_fetch=True, now=NOW + timedelta(days=8, hours=1))
    c = db(env.paths.current)
    assert c.execute("SELECT COUNT(DISTINCT variant_id) FROM observations WHERE axis_id LIKE 'bfcl%Overall%'").fetchone()[0] == 2
    assert status(env, "bfcl")[0] == "green"


def test_scores_out_of_range_hold_the_pull(env):
    base(env, rows=ROWS + [("M5 (FC)", "170%", "", "10%", "O5")])
    run(env)
    st, why = status(env, "bfcl")
    assert st == "yellow" and "out of range" in why


def test_three_failures_turn_red_and_queue(env):
    base(env)
    run(env)
    env.answers["bfcl"] = FetchError("HTTP 503")
    for i in range(1, 4):
        run(env, now=NOW + timedelta(days=i))
        st, why = status(env, "bfcl")
        assert st == ("red" if i == 3 else "yellow"), (i, why)
    c = db(env.paths.current)
    assert c.execute("SELECT COUNT(*) FROM review_queue WHERE kind='source_red'").fetchone()[0] == 1
    # previous good data still in use
    assert c.execute("SELECT COUNT(*) FROM observations WHERE axis_id LIKE 'bfcl%'").fetchone()[0] > 0


def test_missing_required_column_is_red_schema_change(env):
    base(env)
    run(env)
    csv = bfcl_csv(ROWS).decode().replace("Overall Acc", "Overall Accuracy").encode()
    env.answers["bfcl"] = ({"data.csv": csv}, "data = 2026-11-01/score/data_overall.csv")
    run(env, now=NOW + timedelta(days=8))
    st, why = status(env, "bfcl")
    assert st == "red" and "schema changed" in why


def test_archived_is_grey_and_never_rechecked(env):
    base(env)
    reg = env.reg
    reg["sources"][0]["status_override"] = "archived"  # bfcl, for the test
    import yaml
    (env.root / "sources.yaml").write_text(yaml.safe_dump(reg))
    run(env, force=False)
    assert status(env, "bfcl")[0] == "grey"
    s = run(env, force=False, now=NOW + timedelta(days=30))
    assert [p for p in s["pulls"] if p["source"] == "bfcl"][0]["outcome"] == "skipped"


def test_keyed_source_disabled_without_key(env, monkeypatch):
    base(env)
    import yaml
    reg = env.reg
    src = [s for s in reg["sources"] if s["id"] == "aider"][0]
    src["key_env"] = ["DEMO_API_KEY"]
    (env.root / "sources.yaml").write_text(yaml.safe_dump(reg))
    monkeypatch.delenv("DEMO_API_KEY", raising=False)
    run(env)
    st, why = status(env, "aider")
    assert st == "grey" and "DEMO_API_KEY" in why


def test_release_only_when_checks_pass_and_something_changed(env):
    base(env)
    s1 = run(env, force=False)
    assert s1["release"]["published"]
    first = env.paths.current.resolve()
    s2 = run(env, force=False, no_fetch=True)
    assert not s2["release"]["published"] and "nothing changed" in s2["release"]["reason"]
    assert env.paths.current.resolve() == first
    # a change produces a new dated release with a changelog
    env.answers["bfcl"] = ({"data.csv": bfcl_csv([("M1 (FC)", "75%", "", "60%", "O1")] + ROWS[1:])}, "data = 2026-11-01/score/data_overall.csv")
    s3 = run(env, force=False, only=["bfcl"], now=NOW + timedelta(hours=2))
    assert s3["release"]["published"]
    c = db(env.paths.current)
    log = dict(c.execute("SELECT item, detail FROM changelog WHERE kind='summary'").fetchall())
    assert log["scores changed"] == "1"
    assert (env.paths.releases / f"{s3['release']['release']}.changelog.md").exists()
    assert len(list(env.paths.releases.glob("*.sqlite"))) == 2


def test_score_jump_goes_to_queue_and_reject_excludes(env):
    base(env)
    run(env)
    env.answers["bfcl"] = ({"data.csv": bfcl_csv([("M1 (FC)", "10%", "", "60%", "O1")] + ROWS[1:])}, "data = 2026-11-01/score/data_overall.csv")
    run(env, now=NOW + timedelta(days=8))
    c = db(env.paths.current)
    item = c.execute("SELECT item_key FROM review_queue WHERE kind='score_jump'").fetchone()
    assert item and "ext/m1" in item[0]
    # undecided, it stays in the queue in the next release (the new value is now the baseline)
    run(env, no_fetch=True, now=NOW + timedelta(days=8, minutes=30))
    assert db(env.paths.current).execute("SELECT COUNT(*) FROM review_queue WHERE item_key=?", (item[0],)).fetchone()[0] == 1
    state.record_decision(env.paths.review_db, item[0], "score_jump", "reject", "exclude", None, None, "x", "test")
    run(env, no_fetch=True, now=NOW + timedelta(days=8, hours=1))
    c = db(env.paths.current)
    assert c.execute("SELECT COUNT(*) FROM observations WHERE variant_id='ext/m1' AND axis_id LIKE 'bfcl%Overall%'").fetchone()[0] == 0
    assert c.execute("SELECT reason FROM missing_scores WHERE variant_id='ext/m1' AND axis_id LIKE 'bfcl%Overall%'").fetchone()[0] == "excluded_in_review"
    assert c.execute("SELECT COUNT(*) FROM review_queue WHERE kind='score_jump'").fetchone()[0] == 0


def test_decisions_are_applied_and_never_asked_twice(env):
    base(env)
    env.answers["aider"] = ({"polyglot.yml": aider_yml([("o3", "diff", 50.0, "2025-01-01"), ("m2", "diff", 30.0, "2025-01-01")])}, None)
    env.answers["bfcl"] = ({"data.csv": bfcl_csv([("o3-2025-04-16 (FC)", "70%", "", "60%", "OpenAI"), ("Arch-Agent-7B (FC)", "60%", "", "50%", "Katanemo")] + ROWS[1:])},
                           "data = 2026-11-01/score/data_overall.csv")
    run(env)
    c = db(env.paths.current)
    keys = {r[0]: r[1] for r in c.execute("SELECT item_key, kind FROM review_queue")}
    match = [k for k, v in keys.items() if v == "model_match" and "ext/o3" in k][0]
    border = [k for k, v in keys.items() if v == "system_borderline"][0]
    assert c.execute("SELECT ranked FROM models WHERE model_id LIKE 'sys/bfcl/arch-agent%'").fetchone()[0] == 0
    state.record_decision(env.paths.review_db, match, "model_match", "approve", "merge", None, None, "x", "test")
    state.record_decision(env.paths.review_db, border, "system_borderline", "reject", "not_system", None, None, "x", "test")
    run(env, no_fetch=True, now=NOW + timedelta(hours=1))
    c = db(env.paths.current)
    left = {r[0] for r in c.execute("SELECT item_key FROM review_queue")}
    assert match not in left and border not in left
    ids = {r[0] for r in c.execute("SELECT model_id FROM model_aliases WHERE raw_name IN ('o3', 'o3-2025-04-16')")}
    assert len(ids) == 1
    assert c.execute("SELECT kind FROM models WHERE model_id = 'ext/arch-agent-7b'").fetchone()[0] == "model"
    assert c.execute("SELECT COUNT(*) FROM review_decisions").fetchone()[0] == 2
    # a third build asks nothing new about these
    run(env, no_fetch=True, now=NOW + timedelta(hours=2), force=True)
    left = {r[0] for r in db(env.paths.current).execute("SELECT item_key FROM review_queue")}
    assert match not in left and border not in left


def test_dry_run_writes_nothing(env):
    base(env)
    s = run(env, dry_run=True)
    assert not s["release"]["published"]
    assert not env.paths.current.exists()
    assert not env.paths.state_db.exists() or scon(env).execute("SELECT COUNT(*) FROM pulls").fetchone()[0] == 0
    assert not any(env.paths.snapshots.iterdir())
