"""Shared-memory files: poll paths/globs, sha256 per file, emit `memory` events on inventory and change.

Symlinks and non-regular files are skipped (and reported). Each changed version is kept as an owner-only snapshot
(.fleetguard/snapshots/<sha256>, 0600, exact content) so the steward reviews the version the event is about.
"""
from __future__ import annotations

import glob
import os

from .. import fsutil
from ..events import compact_text, make_event, sha256_text
from ..redact import redact
from . import note, source_cfg

NAME = "memory"


def expand(pattern: str) -> list[str]:
    """Files named by a path or glob; a directory (named or matched by the glob) contributes every file under it."""
    found = set()
    for m in glob.glob(os.path.expanduser(pattern), recursive=True):
        if os.path.islink(m) or os.path.isfile(m):  # symlinks are listed so they are reported, never read
            found.add(m)
        elif os.path.isdir(m):
            found.update(os.path.join(d, f) for d, _, fs in os.walk(m) for f in fs)
    return sorted(f for f in found if ".fleetguard" not in f.split(os.sep) and not os.path.basename(f).startswith(".fleetguard-"))


def roots(cfg) -> list[str]:
    """Real paths of the configured memory roots (a directory, a file, or the static prefix of a glob)."""
    out = []
    for pat in cfg["sources"]["memory"].get("paths", []):
        p = os.path.expanduser(pat)
        base = p if os.path.isdir(p) or not any(c in p for c in "*?[") else os.path.dirname(p.split("*")[0].split("?")[0].split("[")[0]) or "."
        out.append(os.path.realpath(base))
    return out


def inside(cfg, uri: str) -> bool:
    real = os.path.realpath(uri)
    return any(real == r or real.startswith(r + os.sep) for r in roots(cfg))


def poll(cfg, cursors, sample=False):
    sc = source_cfg(cfg, NAME)
    if not sc:
        return []
    shas = cursors.setdefault(NAME, {})
    snaps = cfg.state_dir / "snapshots" if hasattr(cfg, "state_dir") else None
    events = []
    for pat in sc.get("paths", []):
        for p in expand(pat):
            try:
                data, _ = fsutil.read_regular(p)  # refuses symlinks and non-regular files
            except OSError:
                note(cursors, NAME, "skipped_symlink_or_non_regular")
                continue
            if redact(p) != p:  # a path that looks like a secret must not be persisted in events or alerts
                note(cursors, NAME, "skipped_secret_like_path")
                continue
            h = sha256_text(data)
            prev = shas.get(p)
            if prev == h:
                continue
            if not sample and snaps is not None:
                snaps.mkdir(mode=0o700, parents=True, exist_ok=True)
                fsutil.write_private(snaps / h, data)
            seq = 0
            if not sample:  # a counter in the key: V2 -> V1 -> V2 gives the second V2 a new event, not a dropped duplicate
                seq = cursors["memory_seq"] = cursors.get("memory_seq", 0) + 1
            events.append(make_event(NAME, "memory-store", "memory", "inventory" if prev is None else "changed",
                                     compact_text(data.decode("utf-8", "replace")), f"{p}@{h}#{seq}", subject=p,
                                     artifact={"uri": p, "sha256": h, "prev_sha256": prev}))
            if not sample:
                shas[p] = h
    return events
