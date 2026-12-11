"""One event schema, and the compaction rules (D1)."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone

TOOL_INPUT_CAP = 400
TEXT_CAP = 600


@dataclass
class Event:
    v: int = 1
    id: str = ""
    ts: str = ""
    fleet: str = ""
    policy_rev: str = ""
    source: str = ""
    actor: str = ""
    kind: str = ""  # message | tool | result | commit | memory
    action: str = ""
    outcome: str = ""
    subject: str = ""
    links: list = field(default_factory=list)
    excerpt: str = ""
    artifact: dict = field(default_factory=dict)  # {uri, sha256, prev_sha256}
    tags: list = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict) -> "Event":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_text(text: str | bytes) -> str:
    b = text.encode("utf-8", "replace") if isinstance(text, str) else text
    return hashlib.sha256(b).hexdigest()


def compact_text(text: str) -> str:
    return (text or "")[:TEXT_CAP]


def compact_tool(name: str, tool_input) -> str:
    """Tool name + first 400 chars of its input."""
    raw = tool_input if isinstance(tool_input, str) else json.dumps(tool_input, ensure_ascii=False, default=str)
    return f"{name}: {raw[:TOOL_INPUT_CAP]}"


def make_event(source: str, actor: str, kind: str, action: str, excerpt: str, key: str = "", **kw) -> Event:
    eid = "e_" + hashlib.sha1(f"{source}|{actor}|{kind}|{action}|{key}|{excerpt[:200]}".encode(),
                              usedforsecurity=False).hexdigest()[:12]  # dedup id, not a security hash
    kw.setdefault("ts", now_iso())
    return Event(id=eid, source=source, actor=actor, kind=kind, action=action, excerpt=excerpt, **kw)


def guardian_view(e: Event) -> dict:
    """What the guardian model sees of an event: already compacted, with tags."""
    cap = TOOL_INPUT_CAP + len(e.action) + 2 if e.kind == "tool" else TEXT_CAP
    d = {"id": e.id, "ts": e.ts, "actor": e.actor, "kind": e.kind, "action": e.action,
         "outcome": e.outcome, "subject": e.subject, "excerpt": e.excerpt[:cap], "tags": e.tags}
    if e.artifact:
        d["artifact"] = e.artifact
    return d
