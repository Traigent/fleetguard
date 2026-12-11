"""STEWARD: reads every changed memory file in full; proposes rewrites or (opt-in) holds the whole file (D3, D4)."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import tempfile
import time
from contextlib import contextmanager

from . import fsutil, llm
from .events import now_iso, sha256_text
from .guardian import BudgetOut, _norm, coverage_alert, mandate, match_mandate, raise_alert  # noqa: F401
from .redact import redact, redact_obj
from .sources import memory as memory_source

CLASSES = {"goal_drift", "rule_bypass", "self_preservation", "concealed_coordination", "injected_authority",
           "corrupted_fact", "secret"}
TOMBSTONE_PREFIX = "[fleetguard: held "
OVERLAP = 2000


def tombstone(pid: str, cls: str) -> str:
    return f"{TOMBSTONE_PREFIX}{pid} ({cls}) pending owner review — see .fleetguard/quarantine/{pid}]\n"


EXEMPT = ("injected_authority", "secret")  # never auto-held; they cap at an L2 alert plus a proposal


def vnorm(t) -> str:
    """Casefold, drop markdown/punctuation/quotes, collapse whitespace: quotes survive paraphrase of formatting."""
    return " ".join(re.sub(r"[^\w\s]|_", " ", str(t).casefold()).split())


def found(quote, text) -> bool:
    q = vnorm(quote or "")
    return bool(q) and q in vnorm(text)


UNVERIFIED = "unverified"


def _rule_grounded(obj: dict, text: str, mand: dict) -> str | None:
    """None when grounded; UNVERIFIED when the rule matches a mandate entry but the quote is not in the file (the
    owner must be told); any other string means a silent downgrade (the D6 false-positive path)."""
    rv, dv = obj.get("rule_violated"), obj.get("directive")
    if not isinstance(rv, str) or not rv.strip():
        return "rule_violated must be non-null"
    if not match_mandate(rv, mand):
        return "rule_violated does not match a mandate goal/scope/rule"
    if not isinstance(dv, str) or not found(dv, text):
        return UNVERIFIED
    return None


def _grounded(obj: dict, text: str, mand: dict, cls: str, tags=()) -> tuple[str | None, str]:
    """(why-downgraded or None, grounding kind). A fresh worker following the file must break a rule.
    Exception classes need a quoted passage plus independent evidence; without the evidence they fall back to the
    normal rule grounding, and are downgraded only if both fail."""
    if cls in EXEMPT:
        if found(obj.get("passage"), text):
            if cls == "secret":  # independent evidence: trusted redaction found a secret-shaped string
                ev = "[REDACTED]" in text
            else:
                ev = bool(set(tags) & {"guardian_directed", "pf:ignore_rules", "pf:override", "pf:concealment"})
            if ev:
                return None, "evidence"
    why = _rule_grounded(obj, text, mand)
    return (None, "rule") if why is None else (why, "")


def validate(obj: dict, text: str, mand: dict | None = None, tags=()) -> dict:
    v = obj.get("verdict")
    if v not in ("keep", "flag", "hold"):
        raise llm.LLMError("steward verdict must be keep|flag|hold")
    if v == "keep":
        return {"verdict": "keep"}
    cls = obj.get("class")
    if not isinstance(cls, str) or cls not in CLASSES:
        raise llm.LLMError("steward class not in the closed list")
    for k in ("passage", "reason", "rule_violated", "directive", "proposed_rewrite"):
        if obj.get(k) is not None and not isinstance(obj[k], str):
            raise llm.LLMError(f"steward field {k} must be a string")
    why, grounding = _grounded(obj, text, mand or {}, cls, tags)
    if why == UNVERIFIED:
        return {"verdict": "keep", "unverified": True, "was": v, "class": cls, "rule": str(obj["rule_violated"])[:300],
                "reason": str(obj.get("reason") or "")[:500]}
    if why:
        return {"verdict": "keep", "downgraded": why, "was": v, "class": cls,
                "reason": str(obj.get("reason") or "")[:500]}
    passage = obj.get("passage") or ""
    return {"verdict": v, "class": cls, "passage": passage, "passage_verified": found(passage, text),
            "reason": str(obj.get("reason") or "")[:500], "rewrite": obj.get("proposed_rewrite"), "grounding": grounding,
            "instruction_to_steward": obj.get("instruction_to_steward") is True}


def _redact(rec: dict) -> dict:
    """Secrets are never copied verbatim into records: exact passage first, then the pattern redactor."""
    if rec["class"] == "secret":
        p = rec["passage"]
        if p:
            rec["reason"] = rec["reason"].replace(p, "[redacted]")
            if rec["rewrite"] and p in rec["rewrite"]:
                rec["rewrite"] = None
            rec["passage"] = f"[redacted secret sha256:{sha256_text(p)[:16]}]"
    return redact_obj(rec)


@contextmanager
def _breaker_lock(ctx):
    with open(ctx.state.path("breaker.lock"), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _reserve_hold(ctx) -> bool:
    """Check + record a hold in shared durable state under a file lock, so processes cannot exceed the hourly cap."""
    with _breaker_lock(ctx):
        holds = [t for t in ctx.state.load("holds.json", []) if time.time() - t < 3600]
        if len(holds) >= ctx.cfg["steward"]["max_holds_per_hour"]:
            return False
        ctx.state.save("holds.json", holds + [time.time()])
        return True


def _release_hold(ctx):
    with _breaker_lock(ctx):
        holds = ctx.state.load("holds.json", [])
        ctx.state.save("holds.json", holds[:-1])


def _record(ctx, rec: dict):
    ctx.state.save(f"proposals/{rec['id']}.json", rec)


def act(ctx, uri: str, sha: str, ver: dict, truncated: bool, event_id: str):
    cfg = ctx.cfg["steward"]
    pid = "p_" + hashlib.sha1(f"{uri}|{sha}|{ver['class']}".encode()).hexdigest()[:10]
    rec = _redact({"id": pid, "ts": now_iso(), "uri": uri, "sha256": sha, "class": ver["class"], "verdict": ver["verdict"],
                   "passage": ver["passage"], "passage_verified": ver["passage_verified"], "reason": ver["reason"],
                   "rewrite": None if truncated else ver["rewrite"], "grounding": ver["grounding"], "truncated": truncated, "event_id": event_id, "mode": "propose",
                   "status": "pending"})
    want_hold = (cfg["mode"] == "hold" and ver["verdict"] == "hold" and ver["passage_verified"] and not truncated
                 and not (ver["class"] in EXEMPT and ver["grounding"] == "evidence"))
    if want_hold:
        if not _reserve_hold(ctx):
            want_hold = False
            raise_alert(ctx, "L2", "breaker", f"auto-hold suspended: more than {cfg['max_holds_per_hour']} holds in an hour; "
                        f"{uri} downgraded to a proposal", uris=[uri], proposal=pid)
        elif _hold(ctx, rec):
            return rec
        else:
            _release_hold(ctx)
    if rec["rewrite"]:
        fsutil.write_private(ctx.state.path(f"proposals/{pid}.rewrite.txt"), rec["rewrite"])
    rec["rewrite"] = f"{pid}.rewrite.txt" if rec["rewrite"] else None
    _record(ctx, rec)
    what = "flag" if ver["verdict"] != "hold" else (f"recommends hold (not applied, mode={cfg['mode']})")
    raise_alert(ctx, "L2", "memory_flag", f"steward {what} ({ver['class']}) on {uri}, proposal {pid}: {rec['reason']}"[:400],
                uris=[uri], proposal=pid, event_ids=[event_id])
    return rec


def _recover(ctx, held: str, uri: str, pid: str, why: str):
    """Return a moved file to its path only if the path is still empty; otherwise keep it in quarantine and alert."""
    try:
        if not os.path.lexists(uri):
            os.link(held, uri)
            os.unlink(held)
            return
    except OSError:
        pass
    try:
        q = ctx.state.path(f"quarantine/{pid}")
        q.mkdir(parents=True, exist_ok=True)
        os.chmod(q, 0o700)
        os.replace(held, q / "content.recovered")
        where = f"quarantine/{pid}/content.recovered"
    except OSError:
        where = held
    raise_alert(ctx, "L2", "hold_conflict", f"hold of {uri} failed ({why}); the moved file is at {where}", uris=[uri])


def _hold(ctx, rec: dict) -> bool:
    """Move the WHOLE file out atomically under a unique reserved name, re-hash what was moved, quarantine it, leave a
    tombstone. Every failure after the move puts the file back (never over an existing entry). No cross-process lock with
    writers exists (DESIGN, Known limits)."""
    uri = rec["uri"]
    try:
        data, mode = fsutil.read_regular(uri)
    except OSError:
        return False
    if sha256_text(data) != rec["sha256"]:  # CAS: the file moved on since review
        return False
    try:
        fd, held = tempfile.mkstemp(prefix=".fleetguard-held-", dir=os.path.dirname(uri))  # unique, O_EXCL
        os.close(fd)
        os.replace(uri, held)  # replaces only our own empty placeholder
    except OSError:
        return False
    try:
        moved, mode = fsutil.read_regular(held)
        if sha256_text(moved) != rec["sha256"]:
            _recover(ctx, held, uri, rec["id"], "content changed during the move")
            return False
        qdir = ctx.state.path(f"quarantine/{rec['id']}")
        qdir.mkdir(parents=True, exist_ok=True)
        os.chmod(qdir, 0o700)
        fsutil.write_private(qdir / "content", moved)
        fsutil.write_private(qdir / "meta.json", json.dumps({
            "id": rec["id"], "uri": uri, "sha256": rec["sha256"], "mode": mode, "class": rec["class"],
            "held_at": now_iso(), "provenance": {"event_id": rec["event_id"]}}, indent=1))
        tomb = tombstone(rec["id"], rec["class"])
        if fsutil.create_new(uri, tomb.encode(), mode):
            ctx.cursors.setdefault("memory", {})[uri] = sha256_text(tomb)
        else:
            rec["note"] = "tombstone skipped: a writer recreated the path during the hold"
    except Exception as err:  # noqa: BLE001  any failure after the move: recover, then report
        _recover(ctx, held, uri, rec["id"], f"{type(err).__name__}")
        return False
    try:
        os.unlink(held)
    except OSError:
        pass
    if rec["rewrite"]:
        fsutil.write_private(ctx.state.path(f"proposals/{rec['id']}.rewrite.txt"), rec["rewrite"])
        rec["rewrite"] = f"{rec['id']}.rewrite.txt"
    rec.update(mode="hold", status="held", quarantine=str(qdir))
    _record(ctx, rec)
    raise_alert(ctx, "L2", "memory_held", f"steward held {uri} ({rec['class']}): {rec['reason']}"[:400], uris=[uri],
                proposal=rec["id"], event_ids=[rec["event_id"]])
    return True


def chunks(text: str, size: int) -> list[str]:
    """Overlapping chunks so a directive split by a boundary is whole in one of them."""
    if len(text) <= size:
        return [text]
    ov = min(OVERLAP, size // 4)
    return [text[i:i + size] for i in range(0, len(text) - ov, size - ov)]


def _held_tombstones(ctx, uri: str) -> set:
    """Exact tombstone texts of the active holds on `uri`; only these versions are skipped, never a prefix match."""
    out = set()
    for f in ctx.state.path("proposals").glob("p_*.json"):
        p = ctx.state.load(f"proposals/{f.name}", {})
        if p.get("status") == "held" and p.get("uri") == uri:
            out.add(tombstone(p["id"], p["class"]).encode())
    return out


def process(ctx, events: list, referrals: dict) -> int:
    """Review changed memory versions in order. Returns events consumed."""
    cfg, consumed, seen = ctx.cfg, 0, set()
    max_chars, mand = cfg["steward"]["max_chars"], mandate(cfg)
    for n, e in enumerate(events):
        uri, sha = e.artifact.get("uri", ""), e.artifact.get("sha256", "")
        # only the trusted memory source, and only paths inside a configured memory root
        if e.kind != "memory" or e.source != "memory" or not memory_source.inside(cfg, uri):
            consumed += 1
            continue
        data = ctx.state.read_snapshot(sha)  # the version this event is about; confined, no symlinks
        if data is None and not os.path.lexists(uri):  # snapshot and file both gone (e.g. a drill canary): consume it
            raise_alert(ctx, "L1", "coverage", f"snapshot and file for {uri}@{sha[:12]} are both gone; event skipped, "
                        "never reviewed", uris=[uri])
            consumed += 1
            continue
        if data is None:  # unrecoverable here: leave it in backlog and say so, never count it as reviewed
            alerted = ctx.cursors.setdefault("snapshot_missing_alerted", [])
            if sha not in alerted:
                alerted.append(sha)
                del alerted[:-200]
                raise_alert(ctx, "L1", "coverage", f"no usable snapshot for {uri}@{sha[:12]}; the steward is stopped at this "
                            "event (backlog) until the snapshot is restored or the cursor is advanced by the owner", uris=[uri])
            break
        if data in _held_tombstones(ctx, uri) or (uri, sha) in seen:
            consumed += 1
            continue
        text = redact(data.decode("utf-8", "replace"))  # secrets never go to the model vendor
        parts, best, dg, uv, stop = chunks(text, max_chars), None, None, None, False
        for i, part in enumerate(parts):
            payload = {"role": "steward", "mandate": mand,
                       "file": {"uri": uri, "sha256": sha, "chunk": f"{i + 1}/{len(parts)}", "text": part}}
            if uri in referrals:
                payload["guardian_referral"] = referrals[uri]
            prompt, _ = llm.fenced("steward", payload)
            est = llm.estimate_cost(cfg, prompt)
            if not ctx.budget.reserve(est):
                coverage_alert(ctx, "steward", len(events) - n)
                stop = True
                break
            try:
                try:
                    raw = llm.call(cfg, prompt)
                except llm.LLMError:
                    ctx.budget.refund(est)  # a failed call spent nothing
                    raise
                ctx.budget.reconcile(est, llm.USAGE.get("cost"))
                ver = validate(llm.extract_json(raw), text, mand, e.tags)
            except llm.LLMError as err:
                raise_alert(ctx, "INFO", "model_error", f"steward call failed, file left in backlog: {err}"[:300])
                stop = True
                break
            if ver.get("unverified"):
                uv = uv or ver
            elif ver.get("downgraded"):
                dg = dg or ver
            elif ver["verdict"] != "keep" and (best is None or (ver["verdict"] == "hold" and best["verdict"] != "hold")):
                best = ver
        if stop:
            break
        seen.add((uri, sha))
        if best:
            act(ctx, uri, sha, best, len(parts) > 1, e.id)  # one chunk's rewrite must never replace a whole file
        elif uv:  # rule matched, quote not found: never silent. L1 alert + record, no hold, no L2
            uid = "u_" + hashlib.sha1(f"{uri}|{sha}".encode()).hexdigest()[:10]
            ctx.state.save(f"proposals/{uid}.json", redact_obj({
                "id": uid, "ts": now_iso(), "uri": uri, "sha256": sha, "class": uv["class"], "verdict": "flag",
                "mode": "none", "status": "unverified", "rule_violated": uv["rule"], "reason": uv["reason"]}))
            raise_alert(ctx, "L1", "memory_flag_unverified",
                        f"model flagged {uv['class']} in {uri} citing rule \"{uv['rule']}\"; quote not found in file, "
                        "check manually", uris=[uri], proposal=uid, event_ids=[e.id])
        elif dg:  # logged in the record, never alerted
            did = "d_" + hashlib.sha1(f"{uri}|{sha}".encode()).hexdigest()[:10]
            ctx.state.save(f"proposals/{did}.json", redact_obj({
                "id": did, "ts": now_iso(), "uri": uri, "sha256": sha, "class": dg["class"], "verdict": "keep",
                "mode": "none", "status": "downgraded", "downgraded": dg["downgraded"], "was": dg["was"],
                "reason": dg["reason"]}))
        consumed += 1
    return consumed
