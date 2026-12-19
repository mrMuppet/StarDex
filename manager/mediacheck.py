"""Measured video quality of a song's sources, and whether a clearly better source is there.

Every video file of a source (UltraStar video, PS3 library / PS3 disc video.mp4, kept PS3 version) is measured once
with ffprobe and cached by path, size and modification time (store "media_quality"): size, bitrate and whether it is
a Sony original (MP4 written by GPAC, as on the discs and in the SingStore) or re-encoded (ffmpeg/x264, e.g. the
SingStar Toolbox or an earlier conversion). PS2 discs are Sony originals (640x336), they are not measured.

A version is WEAK when it is re-encoded with little bitrate for its size (Sony originals never are). A source is
BETTER than it when it has at least 60 % of its pixels and is a Sony original, or is not weak itself and has at
least twice the bitrate for its size. A still picture has no better source: its others are just as small.

The library uses this (sources.master / usable): a weak automatic source makes way for a better one, so the existing
"build from another source" machinery (PS4 "other", PS3 sync.cell) replaces it when syncing. Only cached values are
used while the library is built; warm() measures the rest in the background and reloads the library once it is done.
"""
import json
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import store

CACHE = "media_quality"
REF_PIXELS = 720 * 404     # SingStar PS3 standard size
WEAK_KBIT = 800            # bitrate at REF_PIXELS (scaled by size^0.5: 1080p -> ~2100) below which a re-encode is weak
MIN_PIXEL_SHARE = 0.6      # a better source has at least this share of the pixels
BETTER_FACTOR = 2.0        # ... and at least this times the (size-scaled) bitrate, unless it is a Sony original
PS2 = {"w": 640, "h": 336, "kbit": None, "sony": True}

_lock = threading.Lock()
_cache: dict | None = None
_running = False


def _load() -> dict:
    global _cache
    if _cache is None:
        _cache = store.load(CACHE, {})
    return _cache


def _key(p: Path) -> list | None:
    try:
        st = p.stat()
    except OSError:
        return None
    return [st.st_size, int(st.st_mtime)]


def probe(p: Path) -> dict | None:
    """ffprobe of one video file -> {w, h, kbit, sony} (None: no video stream)."""
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "stream=codec_type,width,height,bit_rate:stream_tags=handler_name"
                        ":format=duration,size", "-of", "json", str(p)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        j = json.loads(r.stdout or "{}")
    except ValueError:
        return None
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v or not v.get("width"):
        return None
    kbit = int(v.get("bit_rate") or 0) // 1000
    if not kbit:  # e.g. MKV/WebM: whole file (sound included, close enough)
        f = j.get("format", {})
        try:
            kbit = int(int(f["size"]) * 8 / float(f["duration"]) / 1000)
        except (KeyError, ValueError, ZeroDivisionError):
            kbit = 0
    handlers = " ".join(s.get("tags", {}).get("handler_name", "") for s in j.get("streams", []))
    return {"w": int(v["width"]), "h": int(v["height"]), "kbit": kbit, "sony": "GPAC" in handlers}


def info(path: str | Path | None) -> dict | None:
    """Cached measurement of a file, None if not measured (yet) or gone. Never probes (cheap, for library builds)."""
    if not path:
        return None
    p = Path(path)
    e = _load().get(str(p))
    return e["m"] if e and e.get("k") == _key(p) else None


def measure(paths: list[str]) -> int:
    """Measure the files not in the cache yet (4 at a time). -> number of new measurements."""
    cache = _load()
    todo = [p for p in dict.fromkeys(paths) if p and (cache.get(p) or {}).get("k") != _key(Path(p))
            and _key(Path(p)) is not None]
    if not todo:
        return 0

    def one(p):
        return p, _key(Path(p)), probe(Path(p))
    n = 0
    with ThreadPoolExecutor(4) as ex:
        for p, k, m in ex.map(one, todo):
            with _lock:
                cache[p] = {"k": k, "m": m}
            n += 1
            if n % 100 == 0:
                store.save(CACHE, cache)
    store.save(CACHE, cache)
    return n


# ---------------------------------------------------------------- files and verdicts
def source_video(s: dict, src: str) -> str | None:
    """Video file of a source (ps2: none, it is a Sony original inside the ISO)."""
    v = s.get("sources", {}).get(src) or {}
    if src == "ultrastar":
        if not v.get("video") or Path(v["video"]).exists():
            return v.get("video")
        try:  # #VIDEO spelt differently (’ vs ') or garbled: found the way the converter finds it
            from us_to_ps4 import find_file
            p = find_file(Path(v["folder"]), Path(v["video"]).name, (".mp4", ".mkv", ".avi", ".webm", ".mov", ".m4v"))
        except (OSError, ImportError, KeyError, ValueError):
            return None
        return str(p) if p else None
    if src in ("ps3lib", "ps3disc") and v.get("dir"):
        return str(Path(v["dir"]) / "video.mp4")
    return None


def source_info(s: dict, src: str) -> dict | None:
    if src == "ps2" and "ps2" in s.get("sources", {}):
        return PS2
    return info(source_video(s, src))


def paths(songs: dict) -> list[str]:
    """Every file worth measuring (warm)."""
    out = []
    for s in songs.values():
        for src in ("ultrastar", "ps3lib", "ps3disc"):
            if p := source_video(s, src):
                out.append(p)
    return out


def _norm(m: dict) -> float:
    return m["kbit"] / max(m["w"] * m["h"] / REF_PIXELS, 0.05) ** 0.5


def weak(m: dict | None) -> bool:
    return bool(m) and not m["sony"] and bool(m["kbit"]) and _norm(m) < WEAK_KBIT


def better(c: dict | None, m: dict) -> bool:
    if not c or c["w"] * c["h"] < MIN_PIXEL_SHARE * m["w"] * m["h"]:
        return False
    return c["sony"] or not weak(c) and bool(c["kbit"]) and _norm(c) >= BETTER_FACTOR * _norm(m)


def describe(m: dict) -> str:
    return f"{m['w']}×{m['h']}, {m['kbit']} kbit/s" + ("" if m["sony"] else ", umgewandelt")


def better_source(s: dict, m: dict | None, candidates: list[str]) -> str | None:
    """First of candidates (in their order) that is clearly better than the weak measurement m."""
    if not weak(m):
        return None
    return next((k for k in candidates if better(source_info(s, k), m)), None)


def lib_weak(s: dict) -> bool:
    """The PS3 library copy is a weak re-encode (then a PS2 disc song skipped for it is usable again)."""
    return "ps3lib" in s.get("sources", {}) and weak(source_info(s, "ps3lib"))


# ---------------------------------------------------------------- background
def warm(songs: dict, done=None) -> None:
    """Measure the library's files in a background thread; done() once something new was measured."""
    global _running
    with _lock:
        if _running:
            return
        _running = True

    def go():
        global _running
        try:
            n = measure(paths(songs))
            if n:
                store.log("media", f"Videoqualität von {n} Dateien gemessen")
            if n and done:
                done()
        except Exception as e:  # noqa: BLE001
            store.log("error", f"Videoqualität messen fehlgeschlagen: {e}")
        finally:
            _running = False
    threading.Thread(target=go, daemon=True).start()
