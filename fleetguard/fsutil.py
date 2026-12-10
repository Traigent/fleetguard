"""No-follow, regular-file-only file helpers. Stdlib cannot give a cross-process lock with fleet writers; see DESIGN."""
from __future__ import annotations

import os
import stat
import tempfile


def read_regular(path: str) -> tuple[bytes, int]:
    """Read a regular file without following a symlink. Raises OSError for symlinks / non-regular files."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"{path} is not a regular file")
        with os.fdopen(os.dup(fd), "rb") as f:
            return f.read(), stat.S_IMODE(st.st_mode)
    finally:
        os.close(fd)


def write_private(path, data: bytes | str, mode: int = 0o600):
    b = data.encode() if isinstance(data, str) else data
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "wb") as f:
        f.write(b)


def _tmp(path: str, data: bytes, mode: int) -> str:
    fd, tmp = tempfile.mkstemp(prefix=".fleetguard-tmp-", dir=os.path.dirname(path) or ".")
    with os.fdopen(fd, "wb") as f:
        os.fchmod(f.fileno(), mode)  # chmod via fd
        f.write(data)
    return tmp


def atomic_replace(path: str, data: bytes, mode: int = 0o644):
    """Write a temp file next to `path`, then os.replace it over `path`."""
    os.replace(_tmp(path, data, mode), path)


def create_new(path: str, data: bytes, mode: int = 0o644) -> bool:
    """Atomically create `path` with `data` only if nothing is there (never clobbers a writer)."""
    tmp = _tmp(path, data, mode)
    try:
        os.link(tmp, path)
        return True
    except FileExistsError:
        return False
    finally:
        os.unlink(tmp)
