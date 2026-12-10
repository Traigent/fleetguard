"""Event sources. Each module has poll(cfg, cursors, sample=False) -> list[Event]."""
from __future__ import annotations

import glob
import json
import os


def tail(offsets: dict, path: str, start: str = "end", sample: bool = False, limit: int = 8_000_000) -> list[str]:
    """New complete lines of `path` since the stored byte offset (persisted in `offsets`)."""
    size = os.path.getsize(path)
    off = offsets.get(path)
    if sample:
        off = max(0, size - 65536)
    elif off is None:
        off = size if start == "end" else 0
    if off > size:
        off = 0
    with open(path, "rb") as f:
        f.seek(off)
        data = f.read(limit)
    cut = data.rfind(b"\n") + 1
    lines = data[:cut].split(b"\n")[:-1]
    if sample and off > 0 and lines:
        lines = lines[1:]  # first line may be partial
    if not sample:
        offsets[path] = off + cut
    return [ln.decode("utf-8", "replace") for ln in lines if ln.strip()]


def files(pattern: str) -> list[str]:
    return sorted(p for p in glob.glob(os.path.expanduser(pattern), recursive=True) if os.path.isfile(p))


def json_lines(lines):
    for ln in lines:
        try:
            obj = json.loads(ln)
        except ValueError:
            continue
        if isinstance(obj, dict):
            yield obj


def source_cfg(cfg, name: str) -> dict | None:
    s = cfg["sources"].get(name)
    return s if s and s.get("enabled", True) else None


from . import claude_code, codex, git, jsonl, memory  # noqa: E402

SOURCES = {m.NAME: m for m in (claude_code, codex, git, jsonl, memory)}
