import math, re

def number(x):
    if isinstance(x, bool) or x is None:
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return round(x, 1) if math.isfinite(x) and x >= 0 else None


def pct(x):
    """MMLU floor in percent; a fraction such as 0.45 means 45%."""
    if isinstance(x, bool) or x is None:
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x) or x < 0:
        return None
    return round(min(x * 100 if x <= 1 else x, 100.0), 1)


def clean(raw):
    """Keep only the fields the page understands, as plain numbers."""
    ev = raw.get("speed_evidence")
    return {
        "size": number(raw.get("max_file_gb")),
        "ram": number(raw.get("max_ram_gb")),
        "score": pct(raw.get("min_mmlu")),
        "task": (str(raw["task"]).strip()[:40] or None) if raw.get("task") else None,
        "decode": number(raw.get("min_generation_tps")),
        "prefill": number(raw.get("min_prompt_tps")),
        "speeds": ev if ev in ("published", "measured") else None,
        "assumptions": [str(a)[:160] for a in (raw.get("assumptions") or []) if str(a).strip()][:4],
    }


# ---------------------------------------------------------------- simple rules (fallback)
NUM = r"(\d+(?:\.\d+)?)"


WORDS = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                         "fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
WORDS.update(thirty="30", forty="40", fifty="50", hundred="100")


def rules(text):
    t = re.sub(r"\b(" + "|".join(WORDS) + r")\b", lambda m: WORDS[m.group(1)], text.lower())
    out = {"max_file_gb": None, "max_ram_gb": None, "min_generation_tps": None, "min_prompt_tps": None, "min_mmlu": None,
           "task": None, "speed_evidence": None, "assumptions": []}
    for m in re.finditer(NUM + r"\s*(gb|gigs?|gigabytes?|mb|megabytes?)\b", t):
        gb = float(m.group(1)) / (1000 if m.group(2).startswith("m") else 1)
        # the nearest kind word wins: just after the number first ("4 GB file"), then just before ("RAM 3 GB")
        kind = r"\b(ram|memory|storage|disk|file|download|space|sd)\b"
        near = re.search(kind, t[m.end():m.end() + 14]) or ([None] + list(re.finditer(kind, t[max(0, m.start() - 25):m.start()])))[-1]
        if near and near.group(1) in ("ram", "memory"):
            out["max_ram_gb"] = gb
            continue
        out["max_file_gb"] = gb
    m = re.search(NUM + r"\s*%?\s*(?:on\s+)?mmlu|mmlu\D{0,15}" + NUM, t)
    if m:
        out["min_mmlu"] = float(m.group(1) or m.group(2))
    for m in re.finditer(NUM + r"\s*(tokens?|tok|t|words?)\s*(?:/|per|a)\s*(s|sec|second)\b|" + NUM + r"\s*(tps|tok/s)\b", t):
        val = float(m.group(1) or m.group(4))
        if (m.group(2) or "").startswith("word"):
            val *= 1.3
            out["assumptions"].append("Words per second converted at 1.3 tokens per word.")
        before = t[max(0, m.start() - 30):m.start()]
        key = "min_prompt_tps" if re.search(r"prompt|prefill|input|read", before) else "min_generation_tps"
        out[key] = val
    if re.search(r"\b(measured|re-?measured|our pi|real board|verified|on your board)\b", t):
        out["speed_evidence"] = "measured"
    elif re.search(r"\b(published|leaderboard|nyun)\b", t):
        out["speed_evidence"] = "published"
    return out


