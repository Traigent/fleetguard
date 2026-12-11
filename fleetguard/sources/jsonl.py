"""Generic JSONL: files in config, or stdin via `fleetguard emit --from jsonl`."""
from __future__ import annotations

import json

from ..events import compact_text, make_event
from . import files, note, source_cfg, tail

NAME = "jsonl"


def _s(obj: dict, k: str) -> str:
    v = obj.get(k)
    return "" if v is None else (v if isinstance(v, str) else json.dumps(v, default=str))


def from_generic(obj, source: str = NAME, key: str = ""):
    """Any valid JSON value becomes an event. Provenance, ids, tags and artifact are ours: fleet-supplied `tags` and
    `artifact` are dropped (tags come only from our prefilter), and wrong field types are coerced to text."""
    if not isinstance(obj, dict):
        obj = {"text": obj if isinstance(obj, str) else json.dumps(obj, default=str)}
    kw = {"ts": _s(obj, "ts") or _s(obj, "timestamp")} if (obj.get("ts") or obj.get("timestamp")) else {}
    if obj.get("excerpt") is not None and obj.get("kind"):  # already our schema
        links = [str(x)[:300] for x in obj["links"][:50]] if isinstance(obj.get("links"), list) else []
        excerpt = _s(obj, "excerpt")
        return make_event(source, _s(obj, "actor"), _s(obj, "kind"), _s(obj, "action"), excerpt, key or excerpt,
                          outcome=_s(obj, "outcome"), subject=_s(obj, "subject"), links=links, **kw)
    text = next((_s(obj, k) for k in ("text", "message", "content", "excerpt") if obj.get(k)), None)
    if text is None:
        text = json.dumps(obj, default=str)
    return make_event(source, _s(obj, "actor") or _s(obj, "agent") or "unknown", _s(obj, "kind") or "message",
                      _s(obj, "action"), compact_text(text), key or text, **kw)


def poll(cfg, cursors, sample=False):
    sc = source_cfg(cfg, NAME)
    if not sc:
        return []
    events = []
    cursors.setdefault(NAME, {})
    for pat in sc.get("paths", []):
        for p in files(pat):
            for ln in tail(cursors, NAME, p, sc.get("start", "end"), sample):
                try:
                    obj = json.loads(ln)
                except ValueError:
                    note(cursors, NAME, "malformed_line")
                    continue
                events.append(from_generic(obj, NAME, f"{p}:{ln.pos}"))
    return events
