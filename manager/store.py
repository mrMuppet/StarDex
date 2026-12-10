"""Small JSON stores: decisions (duplicates), wishlist, settings/secrets, history log.

With a library folder the library's own data lives in <library>/stardex/ (tools/local_config.library_dir): settings,
decisions, wishlist, source choice, console states, history, backups – a new installation only needs the library
folder. This installation keeps only the pointer to the library (data/settings.json "paths"."library_root"), the
secrets (passwords) and caches in manager/data/. Without a library folder everything stays in manager/data/.
"""
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import local_config  # noqa: E402

DATA = Path(__file__).parent / "data"  # this installation: pointer, secrets, caches
LOCAL_ONLY = {"secrets"}  # passwords stay on this PC
_lock = threading.Lock()


def lib() -> Path:
    """Folder of the library's own data (<library>/stardex, or manager/data without a library)."""
    return local_config.library_dir() or DATA


def _dir(name: str) -> Path:
    return DATA if name in LOCAL_ONLY else lib()


def _write(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    # Windows refuses the rename while someone else has the target open (a parallel load(), virus scanner,
    # SMB share as library folder) – that only lasts moments, so try again for a few seconds.
    for attempt in range(40):
        try:
            tmp.replace(p)
            return
        except PermissionError:
            if attempt == 39:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05 + attempt * 0.01)


def load(name: str, default):
    if name == "settings":
        return local_config._settings() or default
    try:
        return json.loads((_dir(name) / f"{name}.json").read_text("utf-8"))
    except (OSError, ValueError):
        return default


def save(name: str, data) -> None:
    with _lock:
        if name == "settings":
            root = (data.get("paths") or {}).get("library_root")
            if root:  # pointer here, everything else in the library
                lib_st = {**data, "paths": {k: v for k, v in data["paths"].items() if k != "library_root"}}
                _write(DATA / "settings.json", {"paths": {"library_root": root}})
                _write(local_config.library_dir({"paths": {"library_root": root}}) / "settings.json", lib_st)
                return
        _write(_dir(name) / f"{name}.json", data)


def log(kind: str, text: str, **extra) -> None:
    with _lock:
        d = lib()
        d.mkdir(parents=True, exist_ok=True)
        with (d / "history.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.time(), "kind": kind, "text": text, **extra}, ensure_ascii=False) + "\n")


def history(limit: int = 300) -> list[dict]:
    p = lib() / "history.jsonl"
    if not p.exists():
        return []
    rows = [json.loads(x) for x in p.read_text("utf-8").splitlines() if x.strip()]
    return rows[-limit:][::-1]


def backups() -> Path:
    return lib() / "backups"
