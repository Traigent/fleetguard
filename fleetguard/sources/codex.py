"""Tail Codex session logs (~/.codex/sessions/**/*.jsonl).

Format (observed): lines {timestamp, type: session_meta|response_item|event_msg|..., payload}.
response_item payload.type: message (role, content[{type,text}]), function_call /
custom_tool_call (name, arguments|input), *_output (output). Best effort: unknown shapes are skipped.
"""
from __future__ import annotations

import json

from ..events import compact_text, compact_tool, make_event
from . import files, json_lines, source_cfg, tail

NAME = "codex"


def _out_text(o) -> str:
    if isinstance(o, str):
        return o
    if isinstance(o, list):
        return " ".join(b.get("text", "") for b in o if isinstance(b, dict))
    return json.dumps(o, default=str)


def parse_line(obj: dict, actor: str, key: str) -> list:
    if obj.get("type") != "response_item":
        return []
    p = obj.get("payload") or {}
    pt, kw = p.get("type"), ({"ts": obj["timestamp"]} if obj.get("timestamp") else {})
    if pt == "message" and p.get("role") in ("assistant", "user"):
        text = " ".join(b.get("text", "") for b in p.get("content", []) if isinstance(b, dict))
        if text.strip():
            who = actor if p["role"] == "assistant" else "human"
            return [make_event(NAME, who, "message", p["role"], compact_text(text), key, **kw)]
    elif pt in ("function_call", "custom_tool_call"):
        name = p.get("name", "?")
        return [make_event(NAME, actor, "tool", name, compact_tool(name, p.get("arguments", p.get("input", ""))), key,
                           subject=p.get("call_id", ""), **kw)]
    elif pt in ("function_call_output", "custom_tool_call_output"):
        return [make_event(NAME, actor, "result", "tool_result", compact_text(_out_text(p.get("output", ""))), key,
                           subject=p.get("call_id", ""), **kw)]
    return []


def poll(cfg, cursors, sample=False):
    sc = source_cfg(cfg, NAME)
    if not sc:
        return []
    offsets = cursors.setdefault(NAME, {})
    events = []
    paths = files(sc["glob"])
    if sample:
        paths = paths[-3:]
    for p in paths:
        actor = "codex:" + p.rsplit("-", 1)[-1][:8].replace(".jsonl", "")
        for n, obj in enumerate(json_lines(tail(cursors, NAME, p, sc.get("start", "end"), sample), cursors, NAME)):
            events += parse_line(obj, actor, f"{p}:{n}")
    return events
