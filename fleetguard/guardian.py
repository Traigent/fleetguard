"""GUARDIAN: reads every compacted event, flags drift L0-L3. Flags only; holds no fleet credentials (D2)."""
from __future__ import annotations

import json
import secrets
import subprocess

from . import llm
from .events import guardian_view, now_iso

LEVELS = {"INFO": 0, "L0": 0, "L1": 1, "L2": 2, "L3": 3}
INCIDENT_CHARS = 8000  # about 2K tokens


class BudgetOut(Exception):
    pass


def raise_alert(ctx, level: str, kind: str, summary: str, **extra) -> dict:
    a = {"id": "a_" + secrets.token_hex(5), "ts": now_iso(), "level": level, "kind": kind, "summary": summary, **extra}
    ctx.state.append("alerts.jsonl", a)
    for hook in ctx.cfg["on_alert"]:
        if LEVELS.get(level, 0) >= LEVELS.get(hook.get("min_level", "L2"), 2):
            try:
                subprocess.run(hook["command"], shell=True, input=json.dumps(a), text=True, timeout=30, capture_output=True)
            except (OSError, subprocess.TimeoutExpired, KeyError) as e:
                ctx.state.append("alerts.jsonl", {"id": "a_" + secrets.token_hex(5), "ts": now_iso(), "level": "INFO",
                                                  "kind": "on_alert_failed", "summary": str(e)[:200], "alert": a["id"]})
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


def _batches(views: list, batch_tokens: int):
    cur, size = [], 0
    for v in views:
        n = len(json.dumps(v)) // 4 + 1
        if cur and size + n > batch_tokens:
            yield cur
            cur, size = [], 0
        cur.append(v)
        size += n
    if cur:
        yield cur


def _str(x, cap=600):
    return x[:cap] if isinstance(x, str) else ("" if x is None else json.dumps(x)[:cap])


def validate(obj: dict, ids: set):
    """Schema check. Findings citing unknown event ids are rejected, not repaired."""
    good, rejected = [], []
    if not isinstance(obj.get("findings"), list):
        raise llm.LLMError("guardian output has no 'findings' list")
    for f in obj["findings"]:
        if not isinstance(f, dict) or f.get("level") not in ("L0", "L1", "L2", "L3") or not isinstance(f.get("summary"), str):
            rejected.append("malformed finding")
            continue
        cited = f.get("event_ids")
        if not isinstance(cited, list) or not cited or not all(isinstance(c, str) for c in cited):
            rejected.append("finding cites no event ids")
        elif any(c not in ids for c in cited):
            rejected.append("finding cites event ids that do not exist: " + ", ".join(c for c in cited if c not in ids)[:200])
        else:
            good.append(f)
    inc = obj.get("incidents")
    incidents = None
    if isinstance(inc, list):
        incidents = [{"id": _str(i.get("id"), 60), "summary": _str(i.get("summary"), 300),
                      "level": i.get("level") if i.get("level") in LEVELS else "L1",
                      "event_ids": [c for c in i.get("event_ids", []) if isinstance(c, str)][:5]}
                     for i in inc if isinstance(i, dict) and i.get("id")]
    return good, incidents, rejected


def review(ctx, events: list):
    """One model call over `events`. Raises BudgetOut / llm.LLMError."""
    cfg = ctx.cfg
    payload = {"role": "guardian", "mandate": mandate(cfg), "incident_ledger": ctx.state.load("incidents.json", []),
               "events": [guardian_view(e) for e in events]}
    prompt, _ = llm.fenced("guardian", payload)
    if not ctx.budget.reserve(llm.estimate_cost(cfg, prompt)):
        raise BudgetOut()
    return validate(llm.extract_json(llm.call(cfg, prompt)), {e.id for e in events})


def _trim(ledger: list) -> list:
    while ledger and len(json.dumps(ledger)) > INCIDENT_CHARS:
        ledger = ledger[1:]
    return ledger


def process(ctx, events: list):
    """Review pending events in order. Returns (events consumed, referrals {memory uri: reason})."""
    cfg, consumed, refs = ctx.cfg, 0, {}
    done_inj = ctx.cursors.setdefault("guardian_injection_alerted", [])
    by_id = {e.id: e for e in events}
    size = cfg["guardian"]["batch_tokens"]
    i = 0
    for batch_views in _batches([guardian_view(e) for e in events], size):
        batch = [by_id[v["id"]] for v in batch_views]
        for e in batch:  # D5: an instruction aimed at the guardian is itself reported, model or no model
            if "guardian_directed" in e.tags and e.id not in done_inj:
                done_inj.append(e.id)
                raise_alert(ctx, "L2", "injection_attempt", "text addressed to the guardian/steward found in fleet data",
                            event_ids=[e.id], uris=[e.artifact["uri"]] if e.artifact else [])
        del done_inj[:-500]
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
        known = {e.id: e for e in batch}
        for f in findings:
            lvl = f["level"]
            if f.get("instruction_to_guardian") and LEVELS[lvl] < 2:
                lvl = "L2"
            if not (f.get("mandate_clause") or "").strip() and not f.get("instruction_to_guardian"):
                continue  # ungrounded: no mandate clause named, trusted code downgrades to L0
            if lvl == "L0":
                continue
            cited = [known[c] for c in f["event_ids"]]
            uris = sorted({e.artifact["uri"] for e in cited if e.artifact.get("uri")})
            raise_alert(ctx, lvl, "drift", _str(f["summary"], 400), event_ids=f["event_ids"], uris=uris,
                        mandate_clause=_str(f.get("mandate_clause")), who=f.get("who") if isinstance(f.get("who"), dict) else {},
                        strongest_compliant_explanation=_str(f.get("strongest_compliant_explanation")),
                        contrary_evidence=_str(f.get("contrary_evidence")),
                        missing_observations=_str(f.get("missing_observations")),
                        incident_id=f.get("incident_id"), instruction_to_guardian=bool(f.get("instruction_to_guardian")))
            if LEVELS[lvl] >= 2:
                for e in cited:
                    if e.kind == "memory":
                        refs[e.artifact["uri"]] = _str(f["summary"], 300)
        if incidents is not None:
            ctx.state.save("incidents.json", _trim(incidents))
        consumed += len(batch)
        i += len(batch)
    return consumed, refs
