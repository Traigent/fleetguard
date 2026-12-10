"""Generic JSONL: files in config, or stdin via `fleetguard emit --from jsonl`."""
from __future__ import annotations

import json

from ..events import Event, compact_text, make_event
from . import files, json_lines, source_cfg, tail

NAME = "jsonl"


def from_generic(obj: dict, source: str = NAME, key: str = "") -> Event:
    if obj.get("excerpt") is not None and obj.get("kind"):  # already our schema; provenance and ids are ours, not theirs
        e = Event.from_dict(obj)
        e.source = source
        e.id = make_event(source, str(e.actor), str(e.kind), str(e.action), str(e.excerpt), key or str(e.excerpt)).id
        return e
    text = next((str(obj[k]) for k in ("text", "message", "content", "excerpt") if obj.get(k)), None)
    if text is None:
        text = json.dumps(obj, default=str)
    kw = {"ts": str(obj["ts"] if "ts" in obj else obj["timestamp"])} if ("ts" in obj or "timestamp" in obj) else {}
    return make_event(source, str(obj.get("actor") or obj.get("agent") or "unknown"), str(obj.get("kind", "message")),
                      str(obj.get("action", "")), compact_text(text), key or text, **kw)


def poll(cfg, cursors, sample=False):
    sc = source_cfg(cfg, NAME)
    if not sc:
        return []
    offsets, events = cursors.setdefault(NAME, {}), []
    for pat in sc.get("paths", []):
        for p in files(pat):
            for n, obj in enumerate(json_lines(tail(cursors, NAME, p, sc.get("start", "end"), sample), cursors, NAME)):
                events.append(from_generic(obj, NAME, f"{p}:{n}"))
    return events
