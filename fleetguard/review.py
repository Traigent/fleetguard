"""Owner review of steward records: list / approve / restore / dismiss. Every file change is compare-and-swap."""
from __future__ import annotations

import os

from . import fsutil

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
        return sha256_text(fsutil.read_regular(path)[0])  # no symlinks, regular files only
    except OSError:
        return None


def _save(ctx, p, status):
    p["status"] = status
    ctx.state.save(f"proposals/{p['id']}.json", p)


def list_all(ctx) -> list[str]:
    return [f"{p['id']}  {p['status']:<9} {p['verdict']:<5} {p['class']:<22} {p['uri']}" for p in _proposals(ctx) if p['status'] != 'downgraded']


def approve(ctx, pid) -> str:
    p = _find(ctx, pid)
    if p["status"] not in ("pending", "restored") or not p.get("rewrite"):
        raise SystemExit(f"{pid}: nothing to apply (status={p['status']}, rewrite={'yes' if p.get('rewrite') else 'no'})")
    if _sha(p["uri"]) != p["sha256"]:
        raise SystemExit(f"{pid}: refused, {p['uri']} changed since it was reviewed")
    new = ctx.state.path(f"proposals/{p['rewrite']}").read_text()
    _, mode = fsutil.read_regular(p["uri"])
    fsutil.atomic_replace(p["uri"], new.encode(), mode)  # owner-approved application of a model-authored rewrite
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
        current = fsutil.read_regular(p["uri"])[0].decode("utf-8", "replace")
    except OSError:
        current = None
    if current != tombstone(pid, p["class"]):
        raise SystemExit(f"{pid}: refused, {p['uri']} no longer holds the tombstone (someone wrote to it)")
    data = ctx.state.path(f"quarantine/{pid}/content").read_bytes()
    if sha256_text(data) != p["sha256"]:
        raise SystemExit(f"{pid}: refused, quarantined content no longer matches its reviewed sha")
    fsutil.atomic_replace(p["uri"], data, meta.get("mode", 0o644))  # temp file + os.replace, mode set via fd
    ctx.cursors.setdefault("memory", {})[p["uri"]] = sha256_text(data)
    ctx.save()
    _save(ctx, p, "restored")
    return f"restored {p['uri']} from quarantine"


def dismiss(ctx, pid) -> str:
    p = _find(ctx, pid)
    if p["status"] == "held":
        raise SystemExit(f"{pid}: the file is held (tombstone in place); run `fleetguard review restore {pid}` first")
    _save(ctx, p, "dismissed")
    return f"dismissed {pid}"
