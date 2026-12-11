"""Model identity: variants, systems, safe merges, similarity for the review queue.

Rules (from the v3 review, HANDOFF section 4 "Decisions"):
  * Precisions, quantisations and evaluation modes are variants of one model, never merged scores.
  * Auto-merge only: names that differ by letter case; an ext/ name equal to the repo part of
    exactly one Hugging Face id; aliases already approved in review_decisions.
  * Everything else gets a similarity score; pairs above the threshold go to the review queue.
    The org prefix is never stripped blindly: org is a separate feature that can veto a match.
  * Systems (agents, harnesses, best-of-N, test-time scaling, ensembles, routers, model pairs)
    are not models. They get sys/ ids and are excluded from rankings.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

MATCH_THRESHOLD = 0.85

STRONG_SYSTEM = [
    (re.compile(r"\s\+\s"), "two or more models combined (A + B)"),
    (re.compile(r"(?<![a-z0-9])bo\d+(?![a-z0-9])", re.I), "best-of-N sampling"),
    (re.compile(r"best[\s_-]?of", re.I), "best-of-N sampling"),
    (re.compile(r"(?<![a-z0-9])tts(?![a-z0-9])", re.I), "test-time scaling"),
    (re.compile(r"ensemble", re.I), "ensemble of models"),
    (re.compile(r"multi[\s_-]?agent", re.I), "multi-agent system"),
    (re.compile(r"harness", re.I), "evaluation harness or scaffold"),
]
BORDERLINE_SYSTEM = [
    (re.compile(r"(?<![a-z0-9])agent(s|less)?(?![a-z0-9])", re.I), "name mentions an agent"),
    (re.compile(r"(?<![a-z0-9])rout(er|ing)(?![a-z0-9])", re.I), "name mentions a router"),
]

PRECISION_RX = re.compile(
    r"[-_ .](bf16|fp16|fp8|fp32|int8|int4|awq|gptq|gguf|exl2|mlx|nf4|w4a16|w8a8|[48]bit|q[2-8]_k(?:_[msl])?|q[48]_0)(?=$|[-_ .])",
    re.I)
EFFORT_RX = re.compile(
    r"-(?:(thinking-\d+k|\d+k-thinking|thinking-(?:high|low|medium|minimal)|(?:xhigh|high|low|medium|minimal)-effort)"
    r"(?:-(?:xhigh|high|low|medium|minimal)-effort)?)$", re.I)
PAREN_RX = re.compile(r"\s*\(([^()]*)\)\s*$")


def system_reason(name: str) -> tuple[str, str] | None:
    """('system', why) for a clear system, ('borderline', why) for a name that might be one."""
    for rx, why in STRONG_SYSTEM:
        if rx.search(name):
            return "system", why
    for rx, why in BORDERLINE_SYSTEM:
        if rx.search(name):
            return "borderline", why
    return None


def _vslug(s: str) -> str:
    return re.sub(r"[^a-z0-9.]+", "-", s.lower()).strip("-")


def split_variant(name: str, explicit: str | None = None) -> tuple[str, str]:
    """'Claude-Opus-4-5 (FC)' -> ('Claude-Opus-4-5', 'fc'); 'Llama-3-8B-GGUF' -> ('Llama-3-8B', 'gguf')."""
    base, parts = name.strip(), []
    while (m := PAREN_RX.search(base)):
        parts.insert(0, _vslug(m.group(1)))
        base = base[:m.start()].strip()
    while (m := PRECISION_RX.search(base)):
        parts.append(m.group(1).lower())
        base = (base[:m.start()] + base[m.end():]).strip()
    m = EFFORT_RX.search(base)
    if m:
        parts.append(_vslug(m.group(0)[1:]))
        base = base[:m.start()]
    if explicit:
        parts.append(_vslug(str(explicit)))
    parts = [p for p in parts if p]
    return base, "+".join(dict.fromkeys(parts))


def ext_id(base: str) -> str:
    return "ext/" + re.sub(r"[^a-z0-9._-]+", "-", base.lower()).strip("-")


def sys_id(source: str, name: str) -> str:
    return f"sys/{source}/" + re.sub(r"[^a-z0-9._+-]+", "-", name.lower()).strip("-")


DATE_RX = [re.compile(r"(?<!\d)20\d{2}[-_]?\d{2}[-_]?\d{2}(?!\d)"), re.compile(r"(?<!\d)2[3-6](0[1-9]|1[0-2])(?!\d)")]


MMDD_RX = re.compile(r"(?<![0-9])(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])(?![0-9])")


def dates_in(name: str) -> list[str]:
    """Snapshot dates in a model name (20250514, 2025-05-14, 2507, 05-06), digits only, in order."""
    s = name.lower()
    out = [re.sub(r"\D", "", m.group(0)) for rx in DATE_RX for m in rx.finditer(s)]
    if not out:
        out = [m.group(1) + m.group(2) for m in MMDD_RX.finditer(s)]
    return out


def normalise(name: str) -> str:
    """Lowercase; drop dates, -instruct / -it, punctuation. The org prefix is kept out (it is a separate feature)."""
    s = name.lower()
    s = s.split("/", 1)[1] if "/" in s else s
    for rx in DATE_RX:
        s = rx.sub(" ", s)
    s = re.sub(r"(?<![a-z0-9])(instruct|it)(?![a-z0-9])", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def params_b(name: str) -> float | None:
    m = re.search(r"(?<![a-z0-9.])(\d+(?:\.\d+)?)\s?b(?![a-z0-9])", name.lower())
    return float(m.group(1)) if m else None


def org_of(model_id: str, org: str | None) -> str | None:
    if org:
        return org.strip().lower()
    if "/" in model_id and not model_id.startswith(("ext/", "sys/")):
        return model_id.split("/", 1)[0].lower()
    return None


def _org_same(a: str, b: str) -> bool:
    a2, b2 = re.sub(r"[^a-z0-9]", "", a), re.sub(r"[^a-z0-9]", "", b)
    return a2 == b2 or a2.startswith(b2) or b2.startswith(a2) or SequenceMatcher(None, a2, b2).ratio() >= 0.8


@dataclass
class Candidate:
    model_id: str
    names: set[str] = field(default_factory=set)
    orgs: set[str] = field(default_factory=set)
    params: float | None = None
    sources: set[str] = field(default_factory=set)
    scores: dict[str, float] = field(default_factory=dict)  # axis_id -> value (for the shared-score test)

    @property
    def label(self) -> str:
        return self.model_id.split("/", 1)[1] if self.model_id.startswith("ext/") else self.model_id


def similarity(a: Candidate, b: Candidate) -> tuple[float, dict]:
    na, nb = normalise(a.label), normalise(b.label)
    ta, tb = set(na.split()), set(nb.split())
    jac = len(ta & tb) / len(ta | tb) if ta | tb else 0.0
    seq = SequenceMatcher(None, " ".join(sorted(ta)), " ".join(sorted(tb))).ratio()
    score = 0.6 * jac + 0.4 * seq
    ev = {"name_a": na, "name_b": nb, "token_overlap": round(jac, 3), "sequence_ratio": round(seq, 3)}
    nums_a = [t for t in na.split() if any(c.isdigit() for c in t)]
    nums_b = [t for t in nb.split() if any(c.isdigit() for c in t)]
    if nums_a != nums_b:  # in order: 2.5-pro-05-06 is not 2.5-pro-06-05
        score = min(score, 0.5)
        ev["version_numbers_differ"] = [nums_a, nums_b]
    da, db = dates_in(a.label), dates_in(b.label)
    if da and db and da != db:  # two dated snapshots of a family are different models
        score = min(score, 0.6)
        ev["dates_differ"] = [da, db]
    elif da or db:
        ev["date_on_one_side_only"] = da or db
    if a.orgs and b.orgs:
        same = any(_org_same(x, y) for x in a.orgs for y in b.orgs)
        ev["org"] = "same" if same else f"different ({', '.join(sorted(a.orgs))} vs {', '.join(sorted(b.orgs))})"
        score += 0.05 if same else -0.3
    if a.params and b.params:
        same = abs(a.params - b.params) <= 0.1 * max(a.params, b.params)
        ev["params_b"] = [a.params, b.params]
        score += 0.05 if same else -0.4
    shared = set(a.scores) & set(b.scores)
    if shared:
        identical = sum(1 for k in shared if abs(a.scores[k] - b.scores[k]) < 1e-9)
        ev["shared_axes"] = len(shared)
        ev["identical_scores"] = identical
        if identical == len(shared) and len(shared) >= 2:
            score += 0.2
        elif identical < len(shared):
            score -= 0.2  # the same source lists both with different results
    return max(0.0, min(1.0, score)), ev


def candidate_pairs(cands: list[Candidate], threshold: float = MATCH_THRESHOLD):
    """Pairs at or above the threshold, compared only within a block (first name token)."""
    blocks: dict[str, list[Candidate]] = {}
    for c in cands:
        toks = normalise(c.label).split()
        if toks:
            blocks.setdefault(toks[0], []).append(c)
    for block in blocks.values():
        block.sort(key=lambda c: c.model_id)
        for i, a in enumerate(block):
            for b in block[i + 1:]:
                s, ev = similarity(a, b)
                if s >= threshold:
                    yield a, b, s, ev


class UnionFind:
    def __init__(self):
        self.parent = {}

    def find(self, x):
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b, prefer=None):
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return
        keep = prefer(ra, rb) if prefer else min(ra, rb)
        other = rb if keep == ra else ra
        self.parent[other] = keep
