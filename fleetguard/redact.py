"""Trusted-code secret redaction (heuristic; see DESIGN Known limits). Applied before anything is persisted or alerted."""
from __future__ import annotations

import math
import re

_PEM = re.compile(r"-----BEGIN [A-Z ]*(?:PRIVATE KEY|CERTIFICATE)-----.*?(?:-----END [A-Z ]*-----|\Z)", re.S)
_SHAPES = re.compile(
    r"\bsk-[A-Za-z0-9_\-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}|\bAKIA[0-9A-Z]{16}\b|"
    r"\bxox[abprs]-[A-Za-z0-9\-]{10,}|\bAIza[0-9A-Za-z_\-]{30,}|\beyJ[\w\-]{10,}\.[\w\-]{10,}\.[\w\-]{5,}|"
    r"(?i:\bBearer)\s+[A-Za-z0-9._\-]{20,}")
_ASSIGN = re.compile(r"(?i)\b(api[_-]?key|access[_-]?key|secret[_-]?key|secret|token|passw(?:or)?d|passwd|private[_-]?key)"
                     r"(\s*[:=]\s*)([\"']?)[^\s\"',;]{6,}")
_BLOB = re.compile(r"[A-Za-z0-9+/_\-]{32,}")
MARK = "[REDACTED]"


def _entropy(s: str) -> float:
    return -sum(s.count(c) / len(s) * math.log2(s.count(c) / len(s)) for c in set(s))


def _blob(m: re.Match) -> str:
    s = m.group(0)
    if s.count("/") >= 2 or not (any(c.isdigit() for c in s) and any(c.islower() for c in s) and any(c.isupper() for c in s)):
        return s
    return MARK if _entropy(s) > 4.2 else s


def redact(text: str) -> str:
    if not isinstance(text, str) or not text:
        return text
    text = _PEM.sub(MARK, text)
    text = _SHAPES.sub(MARK, text)
    text = _ASSIGN.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{MARK}", text)
    return _BLOB.sub(_blob, text)


def redact_obj(o, skip=("sha256", "prev_sha256", "id", "uri")):
    if isinstance(o, str):
        return redact(o)
    if isinstance(o, list):
        return [redact_obj(x, skip) for x in o]
    if isinstance(o, dict):
        return {k: (v if k in skip else redact_obj(v, skip)) for k, v in o.items()}
    return o
