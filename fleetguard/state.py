"""The .fleetguard/ state dir: private files, atomic writes, JSONL append."""
from __future__ import annotations

import json
import os
from pathlib import Path


class State:
    def __init__(self, root):
        self.root = Path(root)

    def ensure(self):
        for d in (self.root, self.root / "proposals", self.root / "quarantine"):
            d.mkdir(parents=True, exist_ok=True)
            os.chmod(d, 0o700)
        return self

    def path(self, name: str) -> Path:
        return self.root / name

    def load(self, name: str, default):
        try:
            return json.loads(self.path(name).read_text())
        except (OSError, ValueError):
            return default

    def save(self, name: str, obj, mode=0o600):
        p = self.path(name)
        tmp = p.with_name(p.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f, indent=1, ensure_ascii=False)
        os.replace(tmp, p)

    def append(self, name: str, obj):
        fd = os.open(self.path(name), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")

    def read_snapshot(self, sha: str):
        """Exact content of a memory snapshot, or None. Confined to snapshots/, hash-shaped names, no symlink following."""
        import re
        from . import fsutil
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
            return None
        base = os.path.realpath(self.root / "snapshots")
        path = os.path.join(base, sha)
        if os.path.realpath(path) != path:
            return None
        try:
            return fsutil.read_regular(path)[0]
        except OSError:
            return None

    def read_jsonl(self, name: str) -> list:
        out = []
        try:
            for line in self.path(name).read_text().splitlines():
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
        except OSError:
            pass
        return out
