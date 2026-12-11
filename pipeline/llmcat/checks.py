"""Health checks after each pull, and the source status they lead to.

Status:
  green   pulled within its schedule, all checks passed
  yellow  last pull failed, a check warned, or the data is old. The previous good data stays in use.
  red     failed 3 times in a row, or the schema changed (a required column or key is gone)
  grey    archived (pulled once, never re-checked) or disabled (e.g. no API key)

Two kinds of warning:
  * data warnings (row count jump, new columns, scores out of range, some parse errors):
    the new pull is HELD. It is not used until a person accepts it in the review queue;
    the previous good pull stays in use.
  * freshness warnings (the upstream data is old, our last good pull is overdue):
    the data is used, the source is shown yellow.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from .config import SCHEDULE_SECONDS

PASS, WARN, FAIL, INFO = "pass", "warn", "fail", "info"
ROW_CHANGE_LIMIT = 0.30
PARSE_ERROR_FAIL = 0.10


@dataclass
class Check:
    name: str
    level: str
    message: str
    kind: str = "data"  # data | freshness | schema | fetch


def _age_days(iso: str | None, now: datetime) -> float | None:
    if not iso:
        return None
    try:
        s = iso.replace("Z", "+00:00")
        d = datetime.fromisoformat(s if "T" in s or "+" in s else s + "T00:00:00+00:00")
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return (now - d).total_seconds() / 86400


def pull_checks(src: dict, parsed, prev: dict | None, accepted_columns: set | None,
                upstream_date: str | None, now: datetime) -> list[Check]:
    """Checks on a successfully fetched and parsed pull. prev = the last good pull's row_count/columns."""
    exp = src["expect"]
    out = []
    required = exp.get("required_columns") or exp.get("required_keys") or []
    missing = [c for c in required if c not in parsed.columns]
    if missing:
        out.append(Check("required_columns", FAIL, f"schema changed: missing {', '.join(missing)}", "schema"))
    else:
        out.append(Check("required_columns", PASS, f"all {len(required)} required columns/keys present", "schema"))

    baseline = accepted_columns if accepted_columns is not None else (set(prev["columns"]) if prev else None)
    if baseline is not None:
        new = sorted(parsed.columns - baseline)
        gone = sorted(baseline - parsed.columns - set(missing))
        if new or gone:
            msg = "schema changed:" + (f" new {', '.join(new[:15])}" if new else "") + (f" gone {', '.join(gone[:15])}" if gone else "")
            out.append(Check("columns_changed", WARN, msg, "schema"))
        else:
            out.append(Check("columns_changed", PASS, "same columns as the last good pull", "schema"))

    n = parsed.row_count
    lo, hi = exp.get("rows", [1, 10 ** 9])
    out.append(Check("row_count_range", PASS if lo <= n <= hi else WARN, f"{n} rows (plausible {lo}-{hi})"))
    if prev and prev.get("row_count"):
        change = abs(n - prev["row_count"]) / prev["row_count"]
        out.append(Check("row_count_change", WARN if change > ROW_CHANGE_LIMIT else PASS,
                         f"{n} rows vs {prev['row_count']} last good ({change:.0%} change, limit {ROW_CHANGE_LIMIT:.0%})"))

    bad = []
    for r in parsed.rows:
        for key, v in r.scores.items():
            a = parsed.axes.get(key)
            if v is None or a is None:
                continue
            if (a.lo is not None and v < a.lo) or (a.hi is not None and v > a.hi):
                bad.append(f"{r.name} {key}={v}")
    out.append(Check("score_range", WARN if bad else PASS,
                     f"{len(bad)} scores out of range: {'; '.join(bad[:5])}" if bad else "all scores within their declared range"))

    notes = getattr(parsed, "notes", None) or []
    if notes:
        out.append(Check("parse_notes", INFO, f"{len(notes)} note(s): " + "; ".join(notes[:3])))
    nerr = len(parsed.errors)
    frac = nerr / max(n + nerr, 1)
    level = FAIL if frac > PARSE_ERROR_FAIL else (WARN if nerr else PASS)
    out.append(Check("parse_errors", level, f"{nerr} parse errors ({frac:.1%}); first: {parsed.errors[0]}" if nerr else "no parse errors"))

    max_age = exp.get("max_upstream_age_days")
    age = _age_days(upstream_date, now)
    if max_age and age is not None:
        out.append(Check("upstream_age", WARN if age > max_age else PASS,
                         f"upstream data dated {upstream_date[:10]} ({age:.0f} days old, limit {max_age})", "freshness"))
    elif age is not None:
        out.append(Check("upstream_age", INFO, f"upstream data dated {upstream_date[:10]} ({age:.0f} days old)", "freshness"))
    return out


def pull_outcome(checks: list[Check]) -> str:
    """good | held | failed (schema/parse failures fail the pull; data warnings hold it)."""
    if any(c.level == FAIL for c in checks):
        return "failed"
    if any(c.level == WARN and c.kind in ("data", "schema") for c in checks):
        return "held"
    return "good"


def source_status(src: dict, st: dict, last_checks: list[dict], now: datetime) -> tuple[str, str]:
    """(status, reason) from the source's state row and its latest checks."""
    if not src.get("enabled", True):
        return "grey", "disabled in the registry"
    if st.get("last_outcome") == "disabled":
        return "grey", st.get("last_error") or "disabled"
    archived = src.get("status_override") == "archived"
    if archived and st.get("last_good_pull_id"):
        return "grey", "archived: pulled once, not re-checked"
    if any(c["check_name"] == "required_columns" and c["level"] == FAIL for c in last_checks):
        return "red", next(c["message"] for c in last_checks if c["check_name"] == "required_columns")
    fails = st.get("consecutive_failures", 0)
    if fails >= 3:
        return "red", f"failed {fails} times in a row; last error: {st.get('last_error')}"
    if fails:
        return "yellow", f"last pull failed ({fails} in a row): {st.get('last_error')}" + \
            ("; previous good data in use" if st.get("last_good_pull_id") else "; no data yet")
    if st.get("last_outcome") == "held":
        warn = [c["message"] for c in last_checks if c["level"] == WARN]
        return "yellow", "new pull held for review (" + "; ".join(warn[:2]) + "); previous good data in use"
    if not st.get("last_good_pull_id"):
        return "yellow", "no good pull yet"
    age = _age_days(st.get("last_success_at"), now)
    limit = SCHEDULE_SECONDS[src["schedule"]] / 86400 * 1.5
    if age is not None and age > limit:
        return "yellow", f"stale: last good pull {age:.1f} days ago (schedule {src['schedule']})"
    fresh = [c["message"] for c in last_checks if c["level"] == WARN and c["kind"] == "freshness"]
    if fresh:
        return "yellow", "; ".join(fresh)
    return "green", "pulled within schedule, all checks passed"
