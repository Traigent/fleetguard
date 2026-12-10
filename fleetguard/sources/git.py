"""New commits on configured refs: sha, author, changed paths."""
from __future__ import annotations

import subprocess

from ..events import compact_text, make_event
from . import source_cfg

NAME = "git"


def _git(repo, *args) -> str:
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=60)
    return r.stdout if r.returncode == 0 else ""


def poll(cfg, cursors, sample=False):
    sc = source_cfg(cfg, NAME)
    if not sc:
        return []
    cur = cursors.setdefault(NAME, {})
    events = []
    for repo in sc.get("repos", []):
        for ref in sc.get("refs", ["HEAD"]):
            key = f"{repo}@{ref}"
            head = _git(repo, "rev-parse", ref).strip()
            if not head:
                continue
            last = cur.get(key)
            if last is None:  # first run: start from now, no history backlog
                if not sample:
                    cur[key] = head
                continue
            if last == head:
                continue
            out = _git(repo, "log", "--reverse", "--name-only", "--format=%x1e%H%x1f%an%x1f%aI%x1f%s", f"{last}..{head}")
            for rec in out.split("\x1e")[1:]:
                header, _, files_txt = rec.partition("\n")
                sha, author, ts, subj = (header.split("\x1f") + ["", "", "", ""])[:4]
                paths = [p for p in files_txt.splitlines() if p.strip()]
                events.append(make_event(NAME, author, "commit", "commit", compact_text(f"{subj} | {' '.join(paths)}"),
                                         sha, subject=sha, links=paths[:50], ts=ts))
            if not sample:
                cur[key] = head
    return events
