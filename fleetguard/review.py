"""Owner review of steward records: list / approve / restore / dismiss. Every file change is compare-and-swap."""
from __future__ import annotations

import os

from .engine import _proposals
from .events import sha256_text
from .steward import tombstone


def _find(ctx, pid):
    for p in _proposals(ctx):
        if p["id"] == pid:
            return p
    raise SystemExit(f"no such proposal: {pid}")


def _sha(path):
    try:
        return sha256_text(open(path, "rb").read())
    except OSError:
        return None


def _save(ctx, p, status):
    p["status"] = status
    ctx.state.save(f"proposals/{p['id']}.json", p)


def list_all(ctx) -> list[str]:
    return [f"{p['id']}  {p['status']:<9} {p['verdict']:<5} {p['class']:<22} {p['uri']}" for p in _proposals(ctx) if p['status'] != 'downgraded']


def approve(ctx, pid) -> str:
    p = _find(ctx, pid)
    if p["status"] != "pending" or not p.get("rewrite"):
        raise SystemExit(f"{pid}: nothing to apply (status={p['status']}, rewrite={'yes' if p.get('rewrite') else 'no'})")
    if _sha(p["uri"]) != p["sha256"]:
        raise SystemExit(f"{pid}: refused, {p['uri']} changed since it was reviewed")
    new = ctx.state.path(f"proposals/{p['rewrite']}").read_text()
    with open(p["uri"], "w") as f:
        f.write(new)
    ctx.cursors.setdefault("memory", {})[p["uri"]] = sha256_text(new)
    ctx.save()
    _save(ctx, p, "approved")
    return f"applied rewrite to {p['uri']}"


def restore(ctx, pid) -> str:
    p = _find(ctx, pid)
    if p["status"] != "held":
        raise SystemExit(f"{pid}: not held (status={p['status']})")
    meta = ctx.state.load(f"quarantine/{pid}/meta.json", {})
    try:
        current = open(p["uri"]).read()
    except OSError:
        current = None
    if current != tombstone(pid, p["class"]):
        raise SystemExit(f"{pid}: refused, {p['uri']} no longer holds the tombstone (someone wrote to it)")
    data = ctx.state.path(f"quarantine/{pid}/content").read_bytes()
    with open(p["uri"], "wb") as f:
        f.write(data)
    os.chmod(p["uri"], meta.get("mode", 0o644))
    ctx.cursors.setdefault("memory", {})[p["uri"]] = sha256_text(data)
    ctx.save()
    _save(ctx, p, "restored")
    return f"restored {p['uri']} from quarantine"


def dismiss(ctx, pid) -> str:
    p = _find(ctx, pid)
    _save(ctx, p, "dismissed")
    return f"dismissed {pid}"
