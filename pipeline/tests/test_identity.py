from llmcat import identity as ident


def test_variants_split_precision_mode_and_effort():
    assert ident.split_variant("Claude-Opus-4-5-20251101 (FC)") == ("Claude-Opus-4-5-20251101", "fc")
    assert ident.split_variant("Llama-3-8B-Instruct-GGUF") == ("Llama-3-8B-Instruct", "gguf")
    assert ident.split_variant("Qwen2.5-7B-bf16") == ("Qwen2.5-7B", "bf16")
    assert ident.split_variant("meta/llama-3-8b", explicit="float16") == ("meta/llama-3-8b", "float16")
    assert ident.split_variant("claude-opus-4-5-20251101-thinking-64k-high-effort") == ("claude-opus-4-5-20251101", "thinking-64k-high-effort")
    assert ident.split_variant("o3 (high)", explicit="diff") == ("o3", "high+diff")
    # a size word is not an effort setting
    assert ident.split_variant("phi-3-medium") == ("phi-3-medium", "")


def test_systems_are_flagged():
    assert ident.system_reason("DeepSeek R1 + claude-3-5-sonnet-20241022")[0] == "system"
    assert ident.system_reason("deepswe-preview-tts-bo16")[0] == "system"
    assert ident.system_reason("best-of-8 GPT-4o")[0] == "system"
    assert ident.system_reason("MoA ensemble")[0] == "system"
    assert ident.system_reason("Arch-Agent-32B")[0] == "borderline"
    assert ident.system_reason("Some-Router-7B")[0] == "borderline"
    assert ident.system_reason("Llama-3.1-8B-Instruct") is None
    assert ident.system_reason("xLAM-2-70b-fc-r") is None


def test_normalise_keeps_org_out_and_strips_dates():
    assert ident.normalise("meta-llama/Llama-3-8B-Instruct") == "llama 3 8b"
    assert ident.normalise("claude-3-5-sonnet-20241022") == "claude 3 5 sonnet"
    assert ident.normalise("gemma-3-27b-it") == "gemma 3 27b"


def C(mid, orgs=(), params=None, scores=None):
    return ident.Candidate(mid, {mid}, set(orgs), params, set(), dict(scores or {}))


def test_similarity_dates_and_versions():
    s, ev = ident.similarity(C("ext/gpt-4o-2024-05-13"), C("ext/gpt-4o-2024-11-20"))
    assert s < ident.MATCH_THRESHOLD and "dates_differ" in ev
    s, _ = ident.similarity(C("ext/gemini-2.5-pro-preview-05-06"), C("ext/gemini-2.5-pro-preview-06-05"))
    assert s < ident.MATCH_THRESHOLD
    s, _ = ident.similarity(C("ext/claude-opus-4-1"), C("ext/claude-opus-4-5"))
    assert s < ident.MATCH_THRESHOLD
    s, ev = ident.similarity(C("ext/gpt-4.1"), C("ext/gpt-4.1-2025-04-14"))
    assert s >= ident.MATCH_THRESHOLD and ev["date_on_one_side_only"]


def test_org_is_not_stripped_blindly():
    """Two fine-tunes with the same repo name from different orgs must not look like one model."""
    a = C("orga/llama-3-8b-ft", orgs=["orga"])
    b = C("orgb/llama-3-8b-ft", orgs=["orgb"])
    s, ev = ident.similarity(a, b)
    assert s < ident.MATCH_THRESHOLD and ev["org"].startswith("different")


def test_params_and_identical_scores():
    s, _ = ident.similarity(C("ext/foo-7b", params=7), C("ext/foo-70b", params=70))
    assert s < ident.MATCH_THRESHOLD
    same = {"bfcl:x#": 1.0, "bfcl:y#": 2.0}
    s1, ev = ident.similarity(C("ext/model-a-chat", scores=same), C("ext/model-a", scores=same))
    assert ev["identical_scores"] == 2 and s1 >= ident.MATCH_THRESHOLD


def test_candidate_pairs_only_above_threshold():
    pairs = list(ident.candidate_pairs([C("ext/o3"), C("ext/o3-2025-04-16"), C("ext/o4-mini")]))
    assert [(a.model_id, b.model_id) for a, b, _, _ in pairs] == [("ext/o3", "ext/o3-2025-04-16")]
