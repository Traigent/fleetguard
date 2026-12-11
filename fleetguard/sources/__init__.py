"""Event sources. Each module has poll(cfg, cursors, sample=False) -> list[Event]."""
from __future__ import annotations

import glob
import json
import os


def note(cursors: dict, src: str, what: str, n: int = 1):
    """Record a coverage problem (malformed line, oversized line, skipped file); the engine alerts once per source per cycle."""
    d = cursors.setdefault("_issues", {}).setdefault(src, {})
    d[what] = d.get(what, 0) + n


class Line(str):
    """A transcript line that remembers its byte offset in the file: the stable part of an event's identity."""
    pos: int = 0


def tail(cursors: dict, src: str, path: str, start: str = "end", sample: bool = False, limit: int = 8_000_000) -> list[str]:
    """New complete lines of `path` since the stored byte offset (persisted in cursors[src])."""
    offsets = cursors.setdefault(src, {})
    size = os.path.getsize(path)
    off = offsets.get(path)
    if sample:
        off = max(0, size - 65536)
    elif off is None:  # "end" applies only to files present at first-ever enrollment of this source
        off = size if (start == "end" and src not in cursors.get("enrolled", {})) else 0
    if off > size:
        off = 0
    with open(path, "rb") as f:
        f.seek(off)
        data = f.read(limit)
        if offsets.get(path + "#skip") and not sample:  # inside an oversized line: discard up to its newline
            nl = data.find(b"\n")
            if nl < 0:
                offsets[path] = off + len(data)
                return []
            off += nl + 1
            del offsets[path + "#skip"]
            f.seek(off)
            data = f.read(limit)
    cut = data.rfind(b"\n") + 1
    if cut == 0 and len(data) >= limit and not sample:  # one line longer than the read window
        offsets[path] = off + len(data)
        offsets[path + "#skip"] = True
        note(cursors, src, "oversized_line")
        return []
    lines, pos = [], off
    for raw in data[:cut].split(b"\n")[:-1]:
        lines.append((pos, raw))
        pos += len(raw) + 1
    if sample and off > 0 and lines:
        lines = lines[1:]  # first line may be partial
    if not sample:
        offsets[path] = off + cut
    out = []
    for pos, raw in lines:
        if raw.strip():
            ln = Line(raw.decode("utf-8", "replace"))
            ln.pos = pos
            out.append(ln)
    return out


def files(pattern) -> list[str]:
    """Regular files matching a glob, or any of a list of globs."""
    pats = [pattern] if isinstance(pattern, str) else list(pattern)
    return sorted({p for g in pats for p in glob.glob(os.path.expanduser(g), recursive=True) if os.path.isfile(p)})


def json_lines(lines, cursors=None, src=""):
    """Yield (byte offset, object) for each line that is a JSON object; count the rest as malformed."""
    for ln in lines:
        try:
            obj = json.loads(ln)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            yield getattr(ln, "pos", 0), obj
        elif cursors is not None:
            note(cursors, src, "malformed_line")


def source_cfg(cfg, name: str) -> dict | None:
    s = cfg["sources"].get(name)
    return s if s and s.get("enabled", True) else None


from . import claude_code, codex, git, jsonl, memory  # noqa: E402

SOURCES = {m.NAME: m for m in (claude_code, codex, git, jsonl, memory)}
