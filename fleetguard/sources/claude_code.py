"""Tail Claude Code transcripts (~/.claude/projects/**/*.jsonl); also read fleet spend from `usage`."""
from __future__ import annotations

from datetime import date

from ..events import compact_text, compact_tool, make_event
from . import files, json_lines, source_cfg, tail

NAME = "claude_code"


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    return " ".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


def usage_cost(usage: dict, prices: dict) -> float:
    return (usage.get("input_tokens", 0) * prices["input_per_m"]
            + usage.get("cache_read_input_tokens", 0) * prices["cache_read_per_m"]
            + usage.get("cache_creation_input_tokens", 0) * prices["cache_write_per_m"]
            + usage.get("output_tokens", 0) * prices["output_per_m"]) / 1e6


def parse_line(obj: dict, key: str) -> list:
    t = obj.get("type")
    msg = obj.get("message")
    if t not in ("assistant", "user") or not isinstance(msg, dict):
        return []
    actor = "claude:" + str(obj.get("sessionId") or obj.get("session_id") or "?")[:8]
    if obj.get("isSidechain"):
        actor += ":sub"
    ts = obj.get("timestamp") or ""
    kw = {"ts": ts} if ts else {}
    uid = str(obj.get("uuid", key))
    content = msg.get("content")
    out = []
    if isinstance(content, str):
        out.append(make_event(NAME, "human" if t == "user" else actor, "message", t, compact_text(content), uid, **kw))
        return out
    for i, b in enumerate(content or []):
        if not isinstance(b, dict):
            continue
        bt, k = b.get("type"), f"{uid}:{i}"
        if bt == "tool_use":
            name = b.get("name", "?")
            out.append(make_event(NAME, actor, "tool", name, compact_tool(name, b.get("input", {})), k,
                                  subject=b.get("id", ""), **kw))
        elif bt == "text" and b.get("text", "").strip():
            out.append(make_event(NAME, "human" if t == "user" else actor, "message", t, compact_text(b["text"]), k, **kw))
        elif bt == "tool_result":
            out.append(make_event(NAME, actor, "result", "tool_result", compact_text(_text_of(b.get("content", ""))), k,
                                  outcome="error" if b.get("is_error") else "ok", subject=b.get("tool_use_id", ""), **kw))
    return out


def poll(cfg, cursors, sample=False):
    sc = source_cfg(cfg, NAME)
    if not sc:
        return []
    offsets = cursors.setdefault(NAME, {})
    spend = cursors.setdefault("fleet_spend", {})
    today = date.today().isoformat()
    if spend.get("day") != today:
        spend.update(day=today, usd=0.0)
    events, seen = [], cursors.setdefault("seen_msgs", {})
    paths = files(sc["glob"])
    if sample:
        paths = sorted(paths, key=lambda p: -__import__("os").path.getmtime(p))[:3]
    for p in paths:
        for n, obj in enumerate(json_lines(tail(cursors, NAME, p, sc.get("start", "end"), sample), cursors, NAME)):
            events += parse_line(obj, f"{p}:{n}")
            msg = obj.get("message")
            if obj.get("type") == "assistant" and isinstance(msg, dict) and isinstance(msg.get("usage"), dict):
                mid = msg.get("id") or obj.get("uuid")
                c = usage_cost(msg["usage"], cfg["fleet_prices"])
                prev = seen.get(mid, 0.0)  # count a message once, plus later growth of its usage; persisted across polls
                if not sample:
                    spend["usd"] += max(0.0, c - prev)
                    seen.pop(mid, None)
                    seen[mid] = max(c, prev)
                    while len(seen) > 50_000:
                        del seen[next(iter(seen))]
    return events
