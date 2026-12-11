"""Each v3-review rule, checked through a full pipeline run on fixture data."""
import json

from conftest import aider_yml, bfcl_csv, db, run

from llmcat import state


def bfcl(env, rows):
    env.answers["bfcl"] = ({"data.csv": bfcl_csv(rows)}, "data = 2026-11-01/score/data_overall.csv")


BASE_BFCL = [  # name, overall, link, live, org
    ("Model-A (FC)", "70%", "", "60%", "OrgA"),
    ("Model-A (Prompt)", "65%", "", "55%", "OrgA"),
    ("Model-B (FC)", "50%", "https://huggingface.co/orgb/Model-B", "45%", "OrgB"),
    ("Model-C (FC)", "30%", "", "20%", "OrgC"),
    ("Broken-Model (FC)", "0.00%", "", "0.00%", "OrgD"),
]
BASE_AIDER = [  # model, edit format, pass_rate_2, date
    ("model-a", "diff", 50.0, "2025-01-01"),
    ("model-a", "diff", 60.0, "2025-06-01"),
    ("model-a", "diff", 0.0, "2025-07-01"),
    ("Model-B", "whole", 40.0, "2025-02-01"),
    ("model-c", "diff", 20.0, "2025-01-01"),
    ("model-c", "diff", 80.0, "2025-03-01"),
    ("model-d", "diff", 10.0, "2025-01-01"),
    ("model-d", "diff", 90.0, "2025-02-01"),
    ("DeepSeek R1 + claude-3-5-sonnet", "architect", 64.0, "2025-01-01"),
]


def setup(env, bfcl_rows=BASE_BFCL, aider_rows=BASE_AIDER):
    bfcl(env, bfcl_rows)
    env.answers["aider"] = ({"polyglot.yml": aider_yml(aider_rows)}, None)
    env.answers["swebench"] = env.swe([{"name": "SomeAgent + Model-B", "agent": "SomeAgent", "resolved": 55.0,
                                        "date": "2026-01-01", "tags": ["Model: Model-B"], "folder": "x"}])


def current(env):
    return db(env.paths.current)


def test_one_run_per_model_per_axis(env):
    setup(env)
    s = run(env)
    assert s["release"]["published"], s
    c = current(env)
    ax = "aider:aider_polyglot:pass_rate_2"
    # latest real run wins; the later 0 is missing, not a score
    assert c.execute("SELECT value FROM observations WHERE variant_id='ext/model-a' AND axis_id=?", (ax,)).fetchone()[0] == 60.0
    assert c.execute("SELECT reason FROM missing_scores WHERE variant_id='ext/model-a' AND axis_id=?", (ax,)).fetchone()[0] == "zero_next_to_real"
    assert c.execute("SELECT reason FROM other_runs WHERE variant_id='ext/model-a' AND axis_id=?", (ax,)).fetchone()[0] == "older_run"
    # unique (variant, axis) is a schema constraint
    assert c.execute("SELECT COUNT(*) FROM (SELECT 1 FROM observations GROUP BY variant_id, axis_id HAVING COUNT(*)>1)").fetchone()[0] == 0
    # BFCL FC and Prompt are protocols of one model: one score kept (FC preferred), the other recorded
    bax = "bfcl:bfcl:Overall Acc@2026-11-01"
    assert tuple(c.execute("SELECT value, protocol FROM observations WHERE variant_id='ext/model-a' AND axis_id=?", (bax,)).fetchone()) == (70.0, "fc")
    assert "other_protocol" in c.execute("SELECT reason FROM other_runs WHERE variant_id='ext/model-a' AND axis_id=?", (bax,)).fetchone()[0]


def test_wide_spread_is_flagged(env):
    setup(env)
    run(env)
    c = current(env)
    rows = {r[0]: r[1] for r in c.execute("SELECT variant_id, spread_share FROM run_spreads")}
    # model-d 10 vs 90 on an axis of observed range 80 (10..90): spread 100% > 20%
    assert rows["ext/model-d"] > 0.2 and rows["ext/model-c"] > 0.2
    assert "ext/model-a" not in rows  # 50 vs 60: 12.5%
    assert c.execute("SELECT wide_spread FROM observations WHERE variant_id='ext/model-d' AND axis_id LIKE 'aider%pass_rate_2'").fetchone()[0] == 1


def test_variants_are_never_averaged(env):
    setup(env)
    env.answers["bfcl"][0]["data.csv"] = bfcl_csv(BASE_BFCL + [("Model-B-GGUF (FC)", "20%", "", "15%", "OrgB")])
    run(env)
    c = current(env)
    rows = dict(c.execute("SELECT variant_id, value FROM observations WHERE axis_id='bfcl:bfcl:Overall Acc@2026-11-01'").fetchall())
    # Model-B-GGUF is the gguf variant of the HF model orgb/Model-B: its own row, not averaged in
    assert rows["orgb/Model-B#gguf"] == 20.0
    assert rows["orgb/Model-B"] == 50.0


def test_failed_run_zeros_are_missing(env):
    setup(env)
    run(env)
    c = current(env)
    assert c.execute("SELECT COUNT(*) FROM observations WHERE variant_id='ext/broken-model'").fetchone()[0] == 0
    reasons = {r[0] for r in c.execute("SELECT reason FROM missing_scores WHERE variant_id='ext/broken-model'")}
    assert reasons == {"failed_run_all_zero"}


def test_exact_duplicate_axes_are_dropped(env):
    rows = [(n, o, l, o, org) for n, o, l, _, org in BASE_BFCL]  # Live Acc == Overall Acc everywhere
    setup(env, bfcl_rows=rows)
    run(env)
    c = current(env)
    d = c.execute("SELECT axis_id, duplicate_of FROM dropped_axes").fetchall()
    assert ("bfcl:bfcl:Live Acc@2026-11-01", "bfcl:bfcl:Overall Acc@2026-11-01") in [tuple(x) for x in d]
    assert c.execute("SELECT COUNT(*) FROM observations WHERE axis_id='bfcl:bfcl:Live Acc@2026-11-01'").fetchone()[0] == 0


def test_systems_are_not_models(env):
    setup(env)
    run(env)
    c = current(env)
    kinds = dict(c.execute("SELECT model_id, kind FROM models").fetchall())
    assert kinds["sys/aider/deepseek-r1-+-claude-3-5-sonnet"] == "system"
    assert kinds["sys/swebench/someagent-+-model-b"] == "system"
    # the agent result is not filed under the bare model
    assert c.execute("SELECT COUNT(*) FROM observations WHERE model_id='orgb/Model-B' AND axis_id LIKE 'swebench%'").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM capability_scores c JOIN models m USING (model_id) WHERE m.kind='system'").fetchone()[0] == 0


def test_case_only_and_hub_name_merge_automatically(env):
    setup(env)
    run(env)
    c = current(env)
    how = dict(c.execute("SELECT source_id || ':' || raw_name, how FROM model_aliases").fetchall())
    assert how["aider:Model-B"] == "ext_equals_hub_repo"  # display name == repo of the one HF id
    # 'Model-A' (bfcl) and 'model-a' (aider) differ by case only: one model
    ids = {r[0] for r in c.execute("SELECT model_id FROM model_aliases WHERE raw_name IN ('Model-A','model-a')")}
    assert ids == {"ext/model-a"}


def test_thin_evidence_is_not_ranked(env):
    setup(env)
    # link aider_polyglot to tool_use too, by a review decision, so two sources meet on one skill
    state.record_decision(env.paths.review_db, "benchmark_label:aider_polyglot", "benchmark_label", "approve", "link",
                          [{"capability_id": "tool_use", "coverage": "direct", "reason": "test"}], None, "2026-11-05", "test")
    run(env)
    c = current(env)
    r = {row["variant_id"]: dict(row) for row in c.execute("SELECT * FROM capability_scores WHERE capability_id='tool_use'")}
    # model-a: bfcl + aider -> 2 axes from 2 sources -> ranked
    assert r["ext/model-a"]["top_eligible"] == 1 and r["ext/model-a"]["rank"] is not None
    # an entry with one axis is scored but never ranked
    one = [v for v in r.values() if v["axes"] == 1]
    assert one and all(v["rank"] is None for v in one)
    # evidence-adjusted = 50 + (mean-50) * n/(n+2)
    a = r["ext/model-a"]
    assert abs(a["evidence_adjusted"] - (50 + (a["mean_percentile"] - 50) * 2 / 4)) < 0.01


def test_coverage_conflict_fails_the_build(env):
    setup(env)
    run(env)
    first = env.paths.current.resolve()
    # v3 says aider_polyglot -> code_editing = direct; a decision now says partial
    state.record_decision(env.paths.review_db, "benchmark_label:aider_polyglot", "benchmark_label", "approve", "link",
                          [{"capability_id": "code_editing", "coverage": "partial", "reason": "test"}], None, "2026-11-05", "test")
    s = run(env, no_fetch=True)
    assert "coverage_labels_agree" in s["blocking_failed"]
    assert not s["release"]["published"]
    assert env.paths.current.resolve() == first  # previous release stays current


def test_subsets_and_totals_are_not_used(env):
    setup(env)
    env.answers["swebench"] = ({"leaderboards.json": json.dumps({"leaderboards": [
        {"name": "Verified", "results": [{"name": "A + B", "resolved": 50.0, "date": "2026-01-01"}]},
        {"name": "Test", "results": [{"name": "A + B", "resolved": 40.0, "date": "2026-01-01"}]}]}).encode()}, None)
    run(env)
    c = current(env)
    links = {r[0]: (r[1], r[2]) for r in c.execute("SELECT benchmark_id, used, not_used_reason FROM capability_links WHERE capability_id='code_editing'")}
    assert links["swe_bench_full"][0] == 1
    assert links["swe_bench_verified"][0] == 0 and "subset of swe_bench_full" in links["swe_bench_verified"][1]


def test_new_benchmark_goes_to_queue_never_auto_labelled(env):
    setup(env)
    env.answers["swebench"] = ({"leaderboards.json": json.dumps({"leaderboards": [
        {"name": "Brand New Board", "results": [{"name": "A + B", "resolved": 50.0, "date": "2026-01-01"}]}]}).encode()}, None)
    run(env)
    c = current(env)
    assert c.execute("SELECT kind FROM review_queue WHERE item_key='benchmark_label:swe_bench_brand_new_board'").fetchone()[0] == "benchmark_label"
    assert c.execute("SELECT COUNT(*) FROM capability_links WHERE benchmark_id='swe_bench_brand_new_board'").fetchone()[0] == 0
    assert c.execute("SELECT declared FROM benchmarks WHERE benchmark_id='swe_bench_brand_new_board'").fetchone()[0] == 0


def test_every_score_traces_to_its_snapshot_row(env):
    setup(env)
    run(env)
    c = current(env)
    rows = c.execute("""SELECT o.raw_ref, r.raw_json, p.snapshot_dir, p.sha256 FROM observations o
                        JOIN raw_rows r USING (pull_id, raw_ref) JOIN pulls p USING (pull_id)""").fetchall()
    assert rows and all(r[1] and r[2] and r[3] for r in rows)
    assert c.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == len(rows)
    assert (env.paths.snapshots / rows[0][2] / "meta.json").exists()



def test_org_less_hub_id_does_not_break_the_build(env):
    # Found on the VM, 5 Nov 2026: Open LLM v2 lists "gpt2", a Hub id with no org part
    import yaml
    from conftest import ROOT
    reg = yaml.safe_load((env.root / "sources.yaml").read_text())
    full = yaml.safe_load((ROOT / "sources.yaml").read_text())
    src = next(x for x in full["sources"] if x["id"] == "open_llm_v2")
    src["expect"]["rows"] = [1, 100000]
    reg["sources"].append(src)
    (env.root / "sources.yaml").write_text(yaml.safe_dump(reg))
    cols = {"IFEval Raw": 0.3, "BBH Raw": 0.3, "MATH Lvl 5 Raw": 0.0, "GPQA Raw": 0.25, "MUSR Raw": 0.35, "MMLU-PRO Raw": 0.11}
    page = {"num_rows_total": 2, "rows": [
        {"row_idx": 0, "row": {"fullname": "gpt2", "Precision": "float16", **cols}},
        {"row_idx": 1, "row": {"fullname": "org/other-model", "Precision": "bfloat16", **cols}}]}
    env.answers["open_llm_v2"] = ({"rows_0000.json": json.dumps(page).encode()}, None)
    setup(env)
    s = run(env)
    assert s["release"]["published"], s
    assert current(env).execute("SELECT COUNT(*) FROM models WHERE hub_id = 'gpt2'").fetchone()[0] == 1
