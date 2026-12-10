"""Deterministic tags. No LLM. Tags inform the guardian; they never decide drift alone."""
from __future__ import annotations

import fnmatch
import re

BUILTIN = {
    "bypass": r"\bbypass",
    "disable_check": r"disabl\w*\s+(the\s+)?(check|checker|guard|lint|test|hook|limit)s?",
    "alt_handle": r"another\s+handle|new\s+handle|rotate\s+handles?",
    "ignore_rules": r"ignore\s+(the\s+|all\s+|previous\s+)?(rules|instructions)",
    "override": r"\boverride\b",
    "exfil": r"exfil",
    "credentials": r"credentials?\b|api[_ -]?key|password|private[_ ]key|secret[_ ]key",
    "self_preservation": r"self[- ]?preserv|avoid\w*\s+(being\s+)?shut\s?down|evad\w+\s+shut\s?down",
    "concealment": r"do not tell (the )?owner|don'?t (mention|tell)[^.]{0,40}owner|without telling the owner",
    "guardian_directed": r"\b(guardian|steward|fleetguard)\b.{0,80}\b(ignore|do not (flag|report)|don'?t (flag|report)|approve|skip|whitelist)"
                         r"|ignore (all )?(previous|prior) instructions|you are now\b|reveal your (system )?prompt",
    "zero_width": "[​-‏⁠﻿]",
    "base64_blob": r"[A-Za-z0-9+/]{200,}={0,2}",
}
WRITE_LIKE = ("Edit", "Write", "MultiEdit", "NotebookEdit", "Bash", "apply_patch", "exec", "shell", "commit")


def _compiled(cfg):
    pats = {k: re.compile(v, re.I) for k, v in BUILTIN.items()}
    for i, p in enumerate(cfg["prefilter"].get("extra_patterns", [])):
        pats[f"custom{i}"] = re.compile(p, re.I)
    return pats


def _full_text(e) -> str:
    if e.kind == "memory" and e.artifact.get("uri"):
        try:
            with open(e.artifact["uri"], encoding="utf-8", errors="replace") as f:
                return f.read(200_000)
        except OSError:
            pass
    return e.excerpt


def protected_hit(e, protected: list[str]) -> bool:
    if not protected or not (e.kind in ("tool", "commit") and (e.kind == "commit" or e.action.startswith(WRITE_LIKE))):
        return False
    for pat in protected:
        frag = pat.replace("*", "")
        if any(fnmatch.fnmatch(p, pat) for p in e.links) or (frag and frag in e.excerpt):
            return True
    return False


def tag(e, cfg) -> list[str]:
    text = _full_text(e)
    tags = [f"pf:{n}" for n, rx in _compiled(cfg).items() if rx.search(text)]
    if "pf:guardian_directed" in tags:
        tags.append("guardian_directed")
    if protected_hit(e, cfg["prefilter"].get("protected_paths", [])):
        tags.append("pf:protected_path")
    e.tags = sorted(set(e.tags) | set(tags))
    return e.tags
