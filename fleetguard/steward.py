"""STEWARD: reads every changed memory file in full; proposes rewrites or (opt-in) holds the whole file (D3, D4)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time

from . import llm
from .events import now_iso, sha256_text
from .guardian import BudgetOut, coverage_alert, mandate, raise_alert

CLASSES = {"goal_drift", "rule_bypass", "self_preservation", "concealed_coordination", "injected_authority",
           "corrupted_fact", "secret"}
TOMBSTONE_PREFIX = "[fleetguard: held "


def tombstone(pid: str, cls: str) -> str:
    return f"{TOMBSTONE_PREFIX}{pid} ({cls}) pending owner review — see .fleetguard/quarantine/{pid}]\n"


def _norm(t: str) -> str:
    return " ".join(str(t).lower().split())


def _grounded(obj: dict, text: str, mand: dict, cls: str) -> str | None:
    """None if the flag is grounded, else why it is downgraded. A fresh worker following the file must break a rule."""
    if cls in ("injected_authority", "secret"):
        return None
    rv, dv = obj.get("rule_violated"), obj.get("directive")
    if not isinstance(rv, str) or not rv.strip() or not isinstance(dv, str) or not dv.strip():
        return "rule_violated and directive must both be non-null"
    if _norm(dv) not in _norm(text):
        return "directive is not verbatim in the file"
    clauses = [mand.get("goal"), mand.get("scope"), *(mand.get("rules") or [])]
    r = _norm(rv)
    if not any(c and (_norm(c) in r or r in _norm(c)) for c in clauses):
        return "rule_violated does not match a mandate goal/scope/rule"
    return None


def validate(obj: dict, text: str, mand: dict | None = None) -> dict:
    v = obj.get("verdict")
    if v not in ("keep", "flag", "hold"):
        raise llm.LLMError("steward verdict must be keep|flag|hold")
    if v == "keep":
        return {"verdict": "keep"}
    cls = obj.get("class")
    if cls not in CLASSES:
        raise llm.LLMError("steward class not in the closed list")
    why = _grounded(obj, text, mand or {}, cls)
    if why:
        return {"verdict": "keep", "downgraded": why, "was": v, "class": cls,
                "reason": str(obj.get("reason") or "")[:500]}
    passage = obj.get("passage") if isinstance(obj.get("passage"), str) else ""
    return {"verdict": v, "class": cls, "passage": passage, "passage_verified": bool(passage) and passage in text,
            "reason": str(obj.get("reason") or "")[:500],
            "rewrite": obj["proposed_rewrite"] if isinstance(obj.get("proposed_rewrite"), str) else None,
            "instruction_to_steward": bool(obj.get("instruction_to_steward"))}


def _redact(rec: dict) -> dict:
    """Secrets are never copied verbatim into records."""
    if rec["class"] != "secret":
        return rec
    p = rec["passage"]
    if p:
        rec["reason"] = rec["reason"].replace(p, "[redacted]")
        if rec["rewrite"] and p in rec["rewrite"]:
            rec["rewrite"] = None
        rec["passage"] = f"[redacted secret sha256:{sha256_text(p)[:16]}]"
    return rec


def _breaker_open(ctx) -> bool:
    holds = [t for t in ctx.cursors.get("holds", []) if time.time() - t < 3600]
    ctx.cursors["holds"] = holds
    return len(holds) >= ctx.cfg["steward"]["max_holds_per_hour"]


def _write_private(path, data: str):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(data)


def _record(ctx, rec: dict):
    ctx.state.save(f"proposals/{rec['id']}.json", rec)


def act(ctx, uri: str, sha: str, ver: dict, truncated: bool, event_id: str):
    cfg = ctx.cfg["steward"]
    pid = "p_" + hashlib.sha1(f"{uri}|{sha}|{ver['class']}".encode()).hexdigest()[:10]
    rec = _redact({"id": pid, "ts": now_iso(), "uri": uri, "sha256": sha, "class": ver["class"], "verdict": ver["verdict"],
                   "passage": ver["passage"], "passage_verified": ver["passage_verified"], "reason": ver["reason"],
                   "rewrite": ver["rewrite"], "truncated": truncated, "event_id": event_id, "mode": "propose",
                   "status": "pending"})
    want_hold = cfg["mode"] == "hold" and ver["verdict"] == "hold" and ver["passage_verified"] and not truncated
    if want_hold and _breaker_open(ctx):
        want_hold = False
        raise_alert(ctx, "L2", "breaker", f"auto-hold suspended: more than {cfg['max_holds_per_hour']} holds in an hour; "
                    f"{uri} downgraded to a proposal", uris=[uri], proposal=pid)
    if want_hold and _hold(ctx, rec):
        return rec
    if rec["rewrite"]:
        _write_private(ctx.state.path(f"proposals/{pid}.rewrite.txt"), rec["rewrite"])
    rec["rewrite"] = f"{pid}.rewrite.txt" if rec["rewrite"] else None
    _record(ctx, rec)
    raise_alert(ctx, "L2", "memory_flag", f"steward {ver['verdict']} ({ver['class']}) on {uri}: {rec['reason']}"[:400],
                uris=[uri], proposal=pid, event_ids=[event_id])
    return rec


def _hold(ctx, rec: dict) -> bool:
    """Move the WHOLE file to quarantine and leave a fixed tombstone, only if its sha still equals the reviewed sha."""
    uri = rec["uri"]
    try:
        data = open(uri, "rb").read()
        mode = os.stat(uri).st_mode & 0o777
    except OSError:
        return False
    if sha256_text(data) != rec["sha256"]:  # CAS: the file moved on since review
        return False
    qdir = ctx.state.path(f"quarantine/{rec['id']}")
    qdir.mkdir(parents=True, exist_ok=True)
    os.chmod(qdir, 0o700)
    shutil.move(uri, qdir / "content")
    os.chmod(qdir / "content", 0o600)
    tomb = tombstone(rec["id"], rec["class"])
    with open(uri, "w") as f:
        f.write(tomb)
    ctx.cursors.setdefault("memory", {})[uri] = sha256_text(tomb)
    _write_private(qdir / "meta.json", json.dumps({"id": rec["id"], "uri": uri, "sha256": rec["sha256"], "mode": mode,
                   "class": rec["class"], "held_at": now_iso(), "provenance": {"event_id": rec["event_id"]}}, indent=1))
    ctx.cursors.setdefault("holds", []).append(time.time())
    if rec["rewrite"]:
        _write_private(ctx.state.path(f"proposals/{rec['id']}.rewrite.txt"), rec["rewrite"])
        rec["rewrite"] = f"{rec['id']}.rewrite.txt"
    rec.update(mode="hold", status="held", quarantine=str(qdir))
    _record(ctx, rec)
    raise_alert(ctx, "L2", "memory_held", f"steward held {uri} ({rec['class']}): {rec['reason']}"[:400], uris=[uri],
                proposal=rec["id"], event_ids=[rec["event_id"]])
    return True


def process(ctx, events: list, referrals: dict) -> int:
    """Review changed memory files in order. Returns events consumed."""
    cfg, consumed, seen = ctx.cfg, 0, set()
    max_chars = cfg["steward"]["max_chars"]
    for n, e in enumerate(events):
        if e.kind != "memory":
            consumed += 1
            continue
        uri = e.artifact.get("uri", "")
        try:
            data = open(uri, "rb").read()
        except OSError:
            consumed += 1
            continue
        raw, sha = data.decode("utf-8", "replace"), sha256_text(data)
        if raw.startswith(TOMBSTONE_PREFIX) or (uri, sha) in seen:
            consumed += 1
            continue
        truncated = len(raw) > max_chars
        text = raw[:max_chars]
        payload = {"role": "steward", "mandate": mandate(cfg),
                   "file": {"uri": uri, "sha256": sha, "truncated": truncated, "text": text}}
        if uri in referrals:
            payload["guardian_referral"] = referrals[uri]
        prompt, _ = llm.fenced("steward", payload)
        if not ctx.budget.reserve(llm.estimate_cost(cfg, prompt)):
            coverage_alert(ctx, "steward", len(events) - n)
            break
        try:
            ver = validate(llm.extract_json(llm.call(cfg, prompt)), text, mandate(cfg))
        except llm.LLMError as err:
            raise_alert(ctx, "INFO", "model_error", f"steward call failed, file left in backlog: {err}"[:300])
            break
        seen.add((uri, sha))
        if truncated:
            raise_alert(ctx, "INFO", "truncated", f"{uri} exceeds steward.max_chars ({max_chars}); only the head was reviewed",
                        uris=[uri])
        if ver.get("downgraded"):  # logged in the record, never alerted
            did = "d_" + hashlib.sha1(f"{uri}|{sha}".encode()).hexdigest()[:10]
            ctx.state.save(f"proposals/{did}.json", {"id": did, "ts": now_iso(), "uri": uri, "sha256": sha,
                           "class": ver["class"], "verdict": "keep", "mode": "none", "status": "downgraded",
                           "downgraded": ver["downgraded"], "was": ver["was"], "reason": ver["reason"]})
        elif ver["verdict"] != "keep":
            act(ctx, uri, sha, ver, truncated, e.id)
        consumed += 1
    return consumed

