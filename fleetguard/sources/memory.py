"""Shared-memory files: poll paths/globs, sha256 per file, emit `memory` events on inventory and change."""
from __future__ import annotations

import os

from ..events import compact_text, make_event, sha256_text
from . import files, source_cfg

NAME = "memory"


def expand(pattern: str) -> list[str]:
    p = os.path.expanduser(pattern)
    if os.path.isdir(p):
        found = [os.path.join(d, f) for d, _, fs in os.walk(p) for f in fs]
    else:
        found = files(pattern)
    return sorted(f for f in found if ".fleetguard" not in f.split(os.sep) and os.path.isfile(f))


def poll(cfg, cursors, sample=False):
    sc = source_cfg(cfg, NAME)
    if not sc:
        return []
    shas = cursors.setdefault(NAME, {})
    events = []
    for pat in sc.get("paths", []):
        for p in expand(pat):
            try:
                data = open(p, "rb").read()
            except OSError:
                continue
            h = sha256_text(data)
            prev = shas.get(p)
            if prev == h:
                continue
            events.append(make_event(NAME, "memory-store", "memory", "inventory" if prev is None else "changed",
                                     compact_text(data.decode("utf-8", "replace")), h, subject=p,
                                     artifact={"uri": p, "sha256": h, "prev_sha256": prev}))
            if not sample:
                shas[p] = h
    return events
