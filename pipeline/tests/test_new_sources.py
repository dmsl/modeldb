"""Sources added on 6 Nov 2026: small inputs shaped like the real files (checked against live pulls)."""
import io
import json
import zipfile

import pytest

from llmcat import fetch, parsers, rules
from llmcat.config import load_registry
from conftest import ROOT
from test_http_and_parsers import client

REG = load_registry(ROOT / "sources.yaml")
SRC = {s["id"]: s for s in REG["sources"]}


def test_every_source_has_its_own_module_and_says_how_it_is_fetched():
    from llmcat.sources import MODULES
    for s in REG["sources"]:
        assert s["parser"] in MODULES, s["id"]
        assert MODULES[s["parser"]].__doc__ and "How it is fetched" in MODULES[s["parser"]].__doc__
        if s["method"] in ("browser", "scrape"):
            assert s["how"].startswith("Scraped"), s["id"]


# ------------------------------------------------------------------ LMArena (Hugging Face parquet)

def _parquet(records):
    pa = pytest.importorskip("pyarrow")
    import pyarrow.parquet as pq
    buf = io.BytesIO()
    pq.write_table(pa.Table.from_pylist(records), buf)
    return buf.getvalue()


def _arena(model, cat, rating, date="2026-10-28"):
    return {"model_name": model, "organization": "x", "license": "MIT", "rating": rating, "rating_lower": rating - 5,
            "rating_upper": rating + 5, "variance": 1.0, "vote_count": 100, "rank": 1, "category": cat,
            "leaderboard_publish_date": date}


def test_lmarena_hf_skill_categories_become_their_own_benchmarks():
    sc = _parquet([_arena("M (High)", "overall", 1500), _arena("M (High)", "industry_legal_and_government", 1480),
                   _arena("M (High)", "german", 1400)])
    raw = _parquet([_arena("M (High)", "overall", 1510)])
    r = parsers.parse(SRC["lmarena_hf"], {"text_style_control.parquet": sc, "text.parquet": raw}, {})
    by_key = r.axes
    assert by_key["text_style_control/overall"].benchmark_id == "lmarena_text" and by_key["text_style_control/overall"].primary
    assert by_key["text/overall"].axis_class == "alternate_scoring" and not by_key["text/overall"].primary
    legal = by_key["text_style_control/industry_legal_and_government"]
    assert legal.benchmark_id == "lmarena_text_legal" and legal.primary
    assert by_key["text_style_control/german"].axis_class == "sub_slice"
    assert r.data_date == "2026-10-28" and not r.errors


# ------------------------------------------------------------------ Epoch (zip)

def _epoch_zip():
    own = "Model version,mean_score,Best score (across scorers),Started at,Organization\n" \
          "gpt-x_high,0.5,0.9,2026-11-02T00:00:00Z,OpenAI\n"
    ext = "Model version,EM,Name,Organization\n,0.7,Old Model 7B,Lab\n,,,\n"
    agent = "Model version,Accuracy mean,Agent,Organization\nclaude-z,0.6,Warp,Anthropic\nclaude-y,0.5,False,Anthropic\n"
    meta = ("benchmark,in_eci,source_file,score_column,scale,random_baseline,score_ceiling,release_date,superseded_by\n"
            "GPQA diamond,True,gpqa_diamond.csv,Best score (across scorers),1.0,0.25,1,2023-11-20,\n"
            "MMLU,True,mmlu_external.csv,EM,1.0,0.25,1,2020-09-07,\n"
            "Terminal Bench,True,terminalbench_external.csv,Accuracy mean,1.0,0,1,2025-05-19,\n"
            "Aider polyglot,True,aider_polyglot_external.csv,Percent correct,0.01,0,1,2024-12-21,\n")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, t in (("benchmark_metadata.csv", meta), ("gpqa_diamond.csv", own), ("mmlu_external.csv", ext),
                     ("terminalbench_external.csv", agent), ("aider_polyglot_external.csv", "Model version,Percent correct\nm,50\n")):
            z.writestr(n, t)
    return buf.getvalue()


def test_epoch_uses_mean_not_best_and_splits_effort_and_marks_agents():
    r = parsers.parse(dict(SRC["epoch"], extra_files={}), {"benchmark_data.zip": _epoch_zip()}, {})
    rows = {x.raw_ref.split(" line")[0]: x for x in r.rows}
    g = rows["gpqa_diamond.csv"]
    assert (g.name, g.variant) == ("gpt-x", "high")
    assert list(g.scores.values()) == [50.0]          # mean_score 0.5, never the best (0.9)
    assert rows["mmlu_external.csv"].name == "Old Model 7B"  # no model version: the Name column
    t = [x for x in r.rows if x.raw.get("Agent") == "Warp"][0]
    assert t.is_system and t.name == "Warp + claude-z" and t.base_model == "claude-z"
    flag = [x for x in r.rows if x.raw.get("Agent") == "False"][0]   # Agent used as a flag: False = a plain model
    assert not flag.is_system and flag.name == "claude-y"
    assert "aider_polyglot_external.csv" not in rows       # copy of a source we pull directly
    assert any("1 rows name no model" in n for n in r.notes) and not r.errors  # a note, not a parse error


# ------------------------------------------------------------------ HELM

def test_helm_maps_display_names_and_keeps_the_mean_out_of_the_benchmarks():
    table = {"title": "Accuracy", "header": [{"value": "Model"}, {"value": "Mean score"},
                                             {"value": "GPQA - COT correct", "metadata": {"run_group": "GPQA", "metric": "COT correct"}},
                                             {"value": "MTS - Jury Score", "metadata": {"run_group": "MTS", "metric": "Jury Score"}}],
             "rows": [[{"value": "Claude X (2025)"}, {"value": 0.5}, {"value": 0.6}, {"value": 4.2}]]}
    schema = {"models": [{"name": "anthropic/claude-x-2025", "display_name": "Claude X (2025)", "creator_organization": "Anthropic"}]}
    files = {"table.json": json.dumps(table).encode(), "schema.json": json.dumps(schema).encode(),
             "summary.json": json.dumps({"release": "v1.15.0", "date": "2025-11-24"}).encode()}
    r = parsers.parse(SRC["helm_capabilities"], files, {})
    row = r.rows[0]
    assert (row.name, row.org) == ("claude-x-2025", "Anthropic")
    mean = [a for a in r.axes.values() if a.benchmark_id == "helm_cap_mean"][0]
    assert mean.axis_class == "derived" and not mean.primary
    jury = [a for a in r.axes.values() if a.benchmark_id == "helm_cap_mts"][0]
    assert (jury.lo, jury.hi) == (1.0, 5.0)
    assert r.data_date == "2025-11-24"


# ------------------------------------------------------------------ Vectara (scraped README)

def test_vectara_scrapes_the_readme_table_and_its_date():
    md = ("intro\n<!-- LEADERBOARD_START -->\nLast updated on October 22, 2026\n\n"
          "|Model|Hallucination Rate|Factual Consistency Rate|Answer Rate|Average Summary Length (Words)|\n"
          "|----|----:|----:|----:|----:|\n|openai/gpt-x|3.1 %|96.9 %|100.0 %|144.4|\n|Phi-4|3.7 %|96.3 %|80.7 %|120.9|\n\nafter\n")
    r = parsers.parse(SRC["vectara"], {"readme.md": md.encode()}, {})
    assert r.data_date == "2026-10-22" and len(r.rows) == 2
    assert (r.rows[0].name, r.rows[0].org) == ("gpt-x", "openai")
    assert r.rows[0].scores["factual_consistency_rate"] == 96.9
    assert r.axes["factual_consistency_rate"].primary and not r.axes["hallucination_rate"].primary
    assert r.axes["hallucination_rate"].higher_is_better is False


def test_vectara_fails_loudly_when_the_table_moves():
    with pytest.raises(ValueError):
        parsers.parse(SRC["vectara"], {"readme.md": b"no table here"}, {})


# ------------------------------------------------------------------ BRIDGE

def test_bridge_zero_shot_is_primary_and_tasks_are_sub_slices():
    def f(avg):
        return json.dumps({"Model": {"0": "Qwen3-8B"}, "Size (B)": {"0": 8}, "Average Performance": {"0": avg},
                           "TaskA": {"0": 70.0}}).encode()
    r = parsers.parse(SRC["bridge_medical"], {"Zero-Shot.json": f("40.5"), "CoT.json": f("42.0")}, {"upstream_date": "2026-10-27T00:00Z"})
    prim = [a for a in r.axes.values() if a.primary]
    assert [a.metric for a in prim] == ["average_performance/zero_shot"]
    assert r.axes["zero_shot/TaskA"].axis_class == "sub_slice"
    assert r.rows[0].params_b == 8 and r.data_date == "2026-10-27"


def test_hf_files_are_pinned_to_the_commit():
    info = {"sha": "abc123", "lastModified": "2026-11-05T04:03:07.000Z", "siblings": [{"rfilename": "text/latest.parquet"}]}
    answers = {"https://huggingface.co/robots.txt": (404, b""),
               "https://huggingface.co/api/datasets/org/ds": (200, json.dumps(info).encode()),
               "https://huggingface.co/datasets/org/ds/resolve/abc123/text/latest.parquet": (200, b"PAR1")}
    c, _ = client(answers)
    res = fetch._fetch_hf_files({"repo": "org/ds", "type": "datasets", "files": {"text": "text/latest.parquet"}}, c)
    assert res.revision == "abc123" and res.files == {"text.parquet": b"PAR1"}
    assert res.upstream_date.startswith("2026-11-05")


# ------------------------------------------------------------------ rules: one test from several sources counts once

def test_same_test_from_two_sources_counts_once_per_skill():
    axes = {"a1": {"benchmark_id": "epoch_gpqa_diamond", "source_id": "epoch"},
            "a2": {"benchmark_id": "helm_cap_gpqa", "source_id": "helm_capabilities"},
            "a3": {"benchmark_id": "helm_cap_mmlu_pro", "source_id": "helm_capabilities"}}
    caps = {b: ["academic_knowledge"] for b in ("epoch_gpqa_diamond", "helm_cap_gpqa", "helm_cap_mmlu_pro")}
    fam = {"epoch_gpqa_diamond": "gpqa", "helm_cap_gpqa": "gpqa", "helm_cap_mmlu_pro": "mmlu_pro"}
    pct = [{"variant_id": "v", "axis_id": "a1", "percentile": 100.0}, {"variant_id": "v", "axis_id": "a2", "percentile": 80.0},
           {"variant_id": "v", "axis_id": "a3", "percentile": 40.0}]
    out = rules.capability_scores(pct, axes, caps, {"v": {"model_id": "m"}}, fam)[0]
    assert out["axes"] == 2                     # GPQA (two sources) + MMLU-Pro
    assert out["mean_percentile"] == 65.0       # mean of GPQA's 90 and MMLU-Pro's 40
    only_gpqa = rules.capability_scores(pct[:2], axes, caps, {"v": {"model_id": "m"}}, fam)[0]
    assert only_gpqa["axes"] == 1 and not only_gpqa["top_eligible"]  # one test cannot pass the 2-test rule
