"""Temporary folders that also work on a network share (the StarDex library on \\\\server\\share, e.g. Q:).

Python 3.12.4+ creates tempfile folders with mode 0o700, which on Windows becomes a restrictive ACL; some SMB shares
refuse that with "Zugriff verweigert" (WinError 5). tempfile.mkdtemp takes that PermissionError for a name clash and
tries the next name - practically forever (PS2 builds hung for hours, 19.12.). These helpers create the folder with a
plain mkdir (default rights) instead and give up after a few names.
"""
import os
import shutil
import uuid
from contextlib import contextmanager
from pathlib import Path


def mkdtemp(dir: str | os.PathLike, prefix: str = "tmp") -> Path:
    base = Path(dir)
    for _ in range(20):
        p = base / f"{prefix}{uuid.uuid4().hex[:10]}"
        try:
            p.mkdir()
            return p
        except FileExistsError:
            continue
    raise FileExistsError(f"kein freier Name für einen temporären Ordner in {base}")


@contextmanager
def tempdir(dir: str | os.PathLike, prefix: str = "tmp"):
    p = mkdtemp(dir, prefix)
    try:
        yield str(p)
    finally:
        shutil.rmtree(p, ignore_errors=True)
