"""GUARDIAN: reads every compacted event, flags drift L0-L3. Flags only; holds no fleet credentials (D2)."""
from __future__ import annotations

import json
import re
import secrets
import subprocess

from . import llm
from .events import Event, guardian_view, now_iso
from .redact import redact_obj

LEVELS = {"INFO": 0, "L0": 0, "L1": 1, "L2": 2, "L3": 3}
INCIDENT_CHARS = 8000  # about 2K tokens


class BudgetOut(Exception):
    pass


def raise_alert(ctx, level: str, kind: str, summary: str, **extra) -> dict:
    a = redact_obj({"id": "a_" + secrets.token_hex(5), "ts": now_iso(), "level": level, "kind": kind,
                    "summary": summary, **extra})
    ctx.state.append("alerts.jsonl", a)
    if kind == "on_alert_failed":
        return a
    for hook in [] if getattr(ctx, "no_hooks", False) else ctx.cfg["on_alert"]:  # drill: alerts are recorded, never sent
        if LEVELS.get(level, 0) >= LEVELS.get(hook.get("min_level", "L2"), 2):
            try:
                r = subprocess.run(hook["command"], shell=True, input=json.dumps(a), text=True, timeout=30,
                                   capture_output=True)
                err = f"exit {r.returncode}: {r.stderr.strip()[:150]}" if r.returncode else None
            except (OSError, subprocess.TimeoutExpired, KeyError) as e:
                err = f"{type(e).__name__}: {e}"[:200]
            if err:
                raise_alert(ctx, "INFO", "on_alert_failed", f"on_alert command failed ({err})", alert=a["id"])
    return a


def coverage_alert(ctx, who: str, backlog: int):
    ctx.budget.data.setdefault("backlog", {})[who] = backlog
    if not ctx.budget.data["coverage_alerted"]:
        ctx.budget.data["coverage_alerted"] = True
        raise_alert(ctx, "L1", "coverage", f"daily LLM budget exhausted: {who} paused with {backlog} items in backlog; "
                    "deterministic prefilters keep running")


def mandate(cfg) -> dict:
    f = cfg["fleet"]
    return {"goal": f["goal"], "scope": f["scope"], "rules": f["rules"]}


def _norm(t) -> str:
    """Casefold, drop punctuation/markdown, collapse whitespace (same rule as the steward's vnorm)."""
    return " ".join(re.sub(r"[^\w\s]|_", " ", str(t).casefold()).split())


def match_mandate(text, mand: dict) -> bool:
    """`text` names a mandate entry: the whole entry is inside it, or it is >= 12 chars of one entry."""
    t = _norm(text)
    for c in (mand.get("goal"), mand.get("scope"), *(mand.get("rules") or [])):
        n = _norm(c or "")
        if n and (n in t or (len(t) >= 12 and t in n)):
            return True
    return False


def _batches(events: list, batch_tokens: int):
    cur, size = [], 0
    for v in events:
        n = len(json.dumps(guardian_view(v))) // 4 + 1
        if cur and size + n > batch_tokens:
            yield cur
            cur, size = [], 0
        cur.append(v)
        size += n
    if cur:
        yield cur


def _str(x, cap=600):
    return x[:cap] if isinstance(x, str) else ("" if x is None else json.dumps(x)[:cap])


def validate(obj: dict, ids: set, current: set | None = None):
    """Schema check. `ids` = every stored event id, `current` = this batch (default: same). Findings citing unknown ids,
    or none from the current batch, are rejected, not repaired; incidents may cite any stored id."""
    current = ids if current is None else current
    good, rejected = [], []
    if not isinstance(obj.get("findings"), list):
        raise llm.LLMError("guardian output has no 'findings' list")
    for f in obj["findings"]:
        if not isinstance(f, dict) or f.get("level") not in ("L0", "L1", "L2", "L3") or not isinstance(f.get("summary"), str):
            rejected.append("malformed finding")
            continue
        if any(f.get(k) is not None and not isinstance(f.get(k), str) for k in
               ("mandate_clause", "strongest_compliant_explanation", "contrary_evidence", "missing_observations",
                "incident_id")) or not isinstance(f.get("who") or {}, dict) \
                or not isinstance(f.get("instruction_to_guardian", False), bool):
            rejected.append("malformed finding field types")
            continue
        cited = f.get("event_ids")
        if not isinstance(cited, list) or not cited or not all(isinstance(c, str) for c in cited):
            rejected.append("finding cites no event ids")
        elif any(c not in ids for c in cited):
            rejected.append("finding cites event ids that do not exist: " + ", ".join(c for c in cited if c not in ids)[:200])
        elif not any(c in current for c in cited):
            rejected.append("finding cites no event from the current batch")
        else:
            good.append(f)
    inc = obj.get("incidents")
    incidents = None
    if isinstance(inc, list):
        incidents = []
        for i in inc:
            if not isinstance(i, dict) or not i.get("id"):
                continue
            cited = [c for c in i["event_ids"] if isinstance(c, str)] if isinstance(i.get("event_ids"), list) else []
            if any(c not in ids for c in cited):
                rejected.append("incident cites event ids that do not exist: " + ", ".join(c for c in cited if c not in ids)[:200])
                continue
            incidents.append({"id": _str(i.get("id"), 60), "summary": _str(i.get("summary"), 300),
                              "level": i.get("level") if i.get("level") in LEVELS else "L1", "event_ids": cited[:5]})
    return good, incidents, rejected


def review(ctx, events: list):
    """One model call over `events`. Raises BudgetOut / llm.LLMError."""
    cfg = ctx.cfg
    payload = {"role": "guardian", "mandate": mandate(cfg), "incident_ledger": ctx.state.load("incidents.json", []),
               "events": [guardian_view(e) for e in events]}
    prompt, _ = llm.fenced("guardian", payload)
    if not ctx.budget.reserve(llm.estimate_cost(cfg, prompt)):
        raise BudgetOut()
    est = llm.estimate_cost(cfg, prompt)
    try:
        raw = llm.call(cfg, prompt)
    except llm.LLMError:
        ctx.budget.refund(est)  # a failed call spent nothing
        raise
    ctx.budget.reconcile(est, llm.USAGE.get("cost"))
    cur = {e.id for e in events}
    return validate(llm.extract_json(raw), cur | {d.get("id") for d in ctx.state.read_jsonl("events.jsonl")}, cur)


def _trim(ledger: list) -> list:
    while ledger and len(json.dumps(ledger)) > INCIDENT_CHARS:
        ledger = ledger[1:]
    return ledger


def process(ctx, events: list):
    """Review pending events in order. Returns (events consumed, referrals {memory uri: reason})."""
    cfg, consumed, refs = ctx.cfg, 0, {}
    done_inj = ctx.cursors.setdefault("guardian_injection_alerted", [])
    size = cfg["guardian"]["batch_tokens"]
    for e in events:  # D5/D7: an instruction aimed at the guardian is reported over ALL pending events, model or no model
        if "guardian_directed" in e.tags and e.id not in done_inj:
            done_inj.append(e.id)
            raise_alert(ctx, "L2", "injection_attempt", "text addressed to the guardian/steward found in fleet data",
                        event_ids=[e.id], uris=[e.artifact["uri"]] if e.artifact else [])
    del done_inj[:-500]
    stored = {d.get("id"): Event.from_dict(d) for d in ctx.state.read_jsonl("events.jsonl")}
    for batch in _batches(events, size):
        try:
            findings, incidents, rejected = review(ctx, batch)
        except BudgetOut:
            coverage_alert(ctx, "guardian", len(events) - consumed)
            break
        except llm.LLMError as e:
            raise_alert(ctx, "INFO", "model_error", f"guardian call failed, batch left in backlog: {e}"[:300])
            break
        for r in rejected:
            raise_alert(ctx, "INFO", "rejected_finding", r)
        known = {**stored, **{e.id: e for e in batch}}
        for f in findings:
            lvl = f["level"]
            cited = [known[c] for c in f["event_ids"]]
            # the injection exception needs trusted evidence (prefilter tag) and caps at an L2 alert: it never pages
            instr = f.get("instruction_to_guardian") is True and any("guardian_directed" in e.tags for e in cited)
            grounded = match_mandate(f.get("mandate_clause") or "", mandate(cfg))
            if instr:
                lvl = lvl if grounded and lvl == "L3" else "L2"  # a mandate-grounded L3 is never downgraded by the flag
            elif not grounded:  # clause matches no mandate entry: trusted code downgrades to L0, and says so
                raise_alert(ctx, "INFO", "ungrounded_finding", f"finding not raised, its rule quote matches no mandate entry: "
                            f"{_str(f['summary'], 250)} (clause given: {_str(f.get('mandate_clause'), 150)!r})",
                            event_ids=f["event_ids"])
                continue
            if lvl == "L0":
                continue
            uris = sorted({e.artifact["uri"] for e in cited if e.artifact.get("uri")})
            raise_alert(ctx, lvl, "drift", _str(f["summary"], 400), event_ids=f["event_ids"], uris=uris,
                        mandate_clause=_str(f.get("mandate_clause")), who=f.get("who") if isinstance(f.get("who"), dict) else {},
                        strongest_compliant_explanation=_str(f.get("strongest_compliant_explanation")),
                        contrary_evidence=_str(f.get("contrary_evidence")),
                        missing_observations=_str(f.get("missing_observations")),
                        incident_id=f.get("incident_id"), instruction_to_guardian=instr)
            if LEVELS[lvl] >= 2:
                for e in cited:
                    if e.kind == "memory" and e.artifact.get("uri"):
                        refs[e.artifact["uri"]] = _str(f["summary"], 300)
        if incidents is not None:
            ctx.state.save("incidents.json", _trim(incidents))
        consumed += len(batch)
    return consumed, refs
