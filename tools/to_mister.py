"""UltraStar song folder -> MiSTer karaoke format ("StarCore", format version 1).

Specification: karaoke-mister/docs/mister_song_format.md (reference: tools/convert/mister_convert.py there).
All conversion happens here on the PC; the MiSTer only decodes. The output folder is a standard UltraStar folder:

  <out>/<Artist - Title>/
    *.txt                  every song .txt of the source folder, byte for byte (never changed)
    <audio>                #AUDIO/#MP3 as is if it is MP3 / plain Ogg Vorbis (detected by content)
    <stem>.mister.ogg      otherwise (AAC/M4A, Opus, FLAC, WAV, Ogg with cover art …), or always with loudness
                           normalisation
    <stem>.mister.mpg      #VIDEO converted: MPEG-1 system stream, 640x360, <= 30 fps, bitrate capped
    stardex_mister.json    what was converted with which options (stays on the PC, not transferred)

The original video is never copied. Outputs newer than their source are kept ("aktuell"). ffmpeg writes into a
temporary file that is renamed only on success.

  python tools/to_mister.py convert SRC [SRC ...] --out DIR [--normalize -14] [--force]
  python tools/to_mister.py check DIR [DIR ...]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath

FORMAT_VERSION = 1
VIDEO_W, VIDEO_H = 640, 360
# Bitrate capped: the ARM's decode cost follows the bitrate (at the cap 32 % of a core, spec of 2026-12-05). The
# search options (rate distortion, trellis, lanczos) only cost time on the PC.
VIDEO_ARGS = ["-sws_flags", "lanczos", "-c:v", "mpeg1video",
              "-mbd", "rd", "-trellis", "2", "-cmp", "2", "-subcmp", "2", "-dia_size", "2",
              "-qmin", "2", "-b:v", "4500k", "-maxrate", "6500k", "-bufsize", "4000k",
              "-bf", "2", "-g", "15", "-an", "-sn", "-dn", "-f", "mpeg"]
# Kept in the sidecar: a video made with other settings is converted again at the next export. Files with the first
# settings (2.5 Mbit/s peak, no "video" entry) stay valid on the MiSTer, so they are not reported as outdated.
VIDEO_OPTS = {"video": "q2 4500k/6500k rd lanczos"}
KEEP_RATES = {"24000/1001", "24/1", "25/1", "30000/1001", "30/1"}
HALVE_RATES = {"50/1": "25/1", "60000/1001": "30000/1001", "60/1": "30/1"}
DEFAULT_RATE = "30/1"
AUDIO_OK = {".mp3": "mp3", ".ogg": "vorbis"}  # extension -> codec the MiSTer decodes
SUFFIX = ".mister"
SIDECAR = "stardex_mister.json"
BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


class SongError(Exception):
    """The song cannot be exported (reason in German for the StarDex UI)."""


# ---------------------------------------------------------------- names
def safe_name(name: str) -> str:
    """Folder name valid on exFAT/FAT32: no \\ / : * ? " < > |, no trailing dot or space."""
    n = BAD_CHARS.sub("_", name).rstrip(". ") or "_"
    return n[:200]


def name_problem(rel: str) -> str:
    for part in PurePosixPath(rel.replace("\\", "/")).parts:
        if BAD_CHARS.search(part) or part != part.rstrip(". "):
            return f"Dateiname „{rel}“ ist auf exFAT/FAT32 ungültig"
    return ""


def mister_name(ref: str, ext: str) -> str:
    """'Clip.mp4' -> 'Clip.mister.mpg' (keeps a sub folder of the reference)."""
    p = PurePosixPath(ref.replace("\\", "/"))
    return str(p.with_name(p.stem + SUFFIX + ext))


# ---------------------------------------------------------------- UltraStar header
def read_txt(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def header(txt: Path) -> dict | None:
    """Header tags (upper-case keys) or None if the file is not a song (no #BPM)."""
    tags = {}
    for line in read_txt(txt).splitlines():
        line = line.strip()
        if not line.startswith("#"):
            if line:
                break
            continue
        k, sep, v = line[1:].partition(":")
        if sep:
            tags.setdefault(k.strip().upper(), v.strip())
    return tags if "BPM" in tags else None


def resolve(folder: Path, ref: str) -> Path | None:
    """File referenced from a .txt, case-insensitive fallback for plain names (like the engine)."""
    if not ref:
        return None
    p = folder / ref
    if p.is_file():
        return p
    if PurePosixPath(ref.replace("\\", "/")).parent != PurePosixPath("."):
        return None
    want = ref.lower()
    return next((f for f in folder.iterdir() if f.is_file() and f.name.lower() == want), None)


def song_txts(folder: Path) -> list[tuple[Path, dict]]:
    out = []
    for t in sorted(folder.glob("*.txt")):
        try:
            h = header(t)
        except OSError:
            h = None
        if h:
            out.append((t, h))
    return out


# ---------------------------------------------------------------- ffmpeg helpers
def _probe(src: Path, *args: str) -> str:
    r = subprocess.run(["ffprobe", "-v", "error", *args, "-of", "default=nw=1:nk=1", str(src)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    return r.stdout


def audio_codec(src: Path) -> str:
    out = _probe(src, "-select_streams", "a:0", "-show_entries", "stream=codec_name").split()
    return out[0] if out else ""


def ogg_problem(src: Path) -> str:
    """Empty if an .ogg is plain Ogg Vorbis with one stream (all the MiSTer decodes), else the reason: embedded cover
    art (ffprobe shows a picture stream) or Opus make its Ogg decoder fail."""
    codecs = _probe(src, "-show_entries", "stream=codec_name").split()
    if codecs == ["vorbis"]:
        return ""
    if "vorbis" not in codecs:
        return f"Ogg mit {', '.join(codecs)} statt Vorbis" if codecs else "Ogg-Datei nicht lesbar"
    return "Ogg mit Zusatzspur, z. B. Cover (" + ", ".join(codecs) + ")"


def duration(src: Path) -> float:
    m = re.search(r"\d+(\.\d+)?", _probe(src, "-show_entries", "format=duration"))
    return float(m.group(0)) if m else 0.0


def output_rate(src: Path) -> str:
    m = re.search(r"\d+/\d+", _probe(src, "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate"))
    rate = m.group(0) if m else ""  # program streams can print e.g. "25/1," -> only the fraction counts
    if rate in KEEP_RATES:
        return rate
    return HALVE_RATES.get(rate, DEFAULT_RATE)


def video_cmd(src: Path, dst: Path) -> list[str]:
    vf = (f"scale={VIDEO_W}:{VIDEO_H}:force_original_aspect_ratio=decrease,"
          f"pad={VIDEO_W}:{VIDEO_H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={output_rate(src)},format=yuv420p")
    return ["-i", str(src), "-map", "0:v:0", "-vf", vf, *VIDEO_ARGS, str(dst)]


def audio_cmd(src: Path, dst: Path, lufs: float | None) -> list[str]:
    """lufs: fixed gain towards this level (loudness.py; measures the source first), None = level unchanged."""
    import loudness
    af = ["-af", loudness.filter_for(src, lufs)[0]] if lufs is not None else []
    return ["-i", str(src), "-map", "0:a:0", "-vn", *af, "-ar", "48000", "-ac", "2", "-c:a", "libvorbis",
            "-q:a", "6", "-f", "ogg", str(dst)]


class Cancelled(Exception):
    pass


def ffmpeg(args: list[str], dst: Path, total: float = 0.0, progress=None, cancelled=None) -> None:
    """Runs ffmpeg into <dst>.tmp and renames on success. progress(fraction 0..1); cancelled() -> True stops."""
    tmp = dst.with_name(dst.name + ".tmp")
    args = args[:-1] + [str(tmp)]
    dst.parent.mkdir(parents=True, exist_ok=True)
    p = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostats", "-y", "-progress", "pipe:1",
                          *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace")
    err: list[str] = []
    import threading
    t = threading.Thread(target=lambda: err.extend(p.stderr), daemon=True)
    t.start()
    try:
        for line in p.stdout:
            if cancelled and cancelled():
                p.kill()
                break
            if progress and total > 0 and line.startswith("out_time_us="):
                try:
                    progress(min(1.0, int(line.split("=", 1)[1]) / 1e6 / total))
                except ValueError:
                    pass
        p.wait()
        t.join(5)
    except BaseException:
        p.kill()
        raise
    if cancelled and cancelled():
        tmp.unlink(missing_ok=True)
        raise Cancelled()
    if p.returncode != 0:
        tmp.unlink(missing_ok=True)
        msg = " ".join(x.strip() for x in err if x.strip())[-400:]
        raise SongError(f"ffmpeg fehlgeschlagen ({p.returncode}): {msg}")
    os.replace(tmp, dst)


# ---------------------------------------------------------------- check (same rules as the engine)
def check_video(mpg: Path) -> str:
    """Empty if the file meets the MiSTer video format, else the reason."""
    with mpg.open("rb") as f:
        b = f.read(1 << 20)
    if len(b) < 16 or b[:4] != b"\x00\x00\x01\xba":
        return "kein MPEG-Program-Stream (Pack-Header fehlt)"
    if b[4] >> 4 != 0x2:
        return "MPEG-2-Program-Stream (nötig: MPEG-1 System Stream, ffmpeg -f mpeg)"
    seq = b.find(b"\x00\x00\x01\xb3")
    if seq < 0 or seq + 12 > len(b):
        return "kein Sequence Header im ersten MiB"
    width = (b[seq + 4] << 4) | (b[seq + 5] >> 4)
    height = ((b[seq + 5] & 0x0F) << 8) | b[seq + 6]
    rate_code = b[seq + 7] & 0x0F
    end = seq + 12
    if b[seq + 11] & 0x02:  # intra quantiser matrix
        end += 64
    if end <= len(b) and b[end - 1] & 0x01:  # non-intra quantiser matrix
        end += 64
    nxt = b.find(b"\x00\x00\x01", end, end + 32)
    if nxt >= 0 and nxt + 3 < len(b) and b[nxt + 3] == 0xB5:
        return "MPEG-2-Video (nötig: MPEG-1, ffmpeg -c:v mpeg1video)"
    if (width, height) != (VIDEO_W, VIDEO_H):
        return f"Größe {width}×{height} (nötig: {VIDEO_W}×{VIDEO_H})"
    if not 1 <= rate_code <= 5:
        return f"Frame-Rate-Code {rate_code} (nötig: 23,976/24/25/29,97/30)"
    return ""


def playable_audio(folder: Path, ref: str) -> Path | None:
    """Lookup order of the engine: <stem>.mister.ogg -> <stem>.mister.mp3 -> the file itself if .mp3/.ogg."""
    if not ref:
        return None
    for ext in (".ogg", ".mp3"):
        p = resolve(folder, mister_name(ref, ext))
        if p:
            return p
    return resolve(folder, ref) if Path(ref).suffix.lower() in AUDIO_OK else None


def playable_video(folder: Path, ref: str) -> Path | None:
    if not ref:
        return None
    p = resolve(folder, mister_name(ref, ".mpg"))
    if p:
        return p
    if Path(ref).suffix.lower() in (".mpg", ".mpeg"):
        return resolve(folder, ref)
    return resolve(folder, str(PurePosixPath(ref.replace("\\", "/")).with_suffix(".mpg")))


def check_folder(folder: Path) -> list[str]:
    """Problems of an exported folder, like `starcore --scan` (empty list = playable)."""
    probs = []
    txts = song_txts(folder)
    if not txts:
        return ["keine UltraStar-.txt mit #BPM"]
    for t, h in txts:
        ref = h.get("AUDIO") or h.get("MP3", "")
        a = playable_audio(folder, ref)
        if not a:
            probs.append(f"{t.name}: kein spielbares Audio für „{ref}“")
        elif a.suffix.lower() == ".ogg" and (pr := ogg_problem(a)):
            probs.append(f"{a.name}: {pr}")
        v = playable_video(folder, h.get("VIDEO", ""))
        if v:
            pr = check_video(v)
            if pr:
                probs.append(f"{v.name}: {pr}")
    return probs


# ---------------------------------------------------------------- convert one song folder
def _fresh(dst: Path, src: Path, side: dict, key: str, opts: dict) -> bool:
    return dst.is_file() and dst.stat().st_mtime >= src.stat().st_mtime and side.get(key) == opts


def _copy(src: Path, dst: Path) -> bool:
    """Copy unchanged (keeps mtime); False if dst is already identical in size and time."""
    if dst.is_file():
        a, b = src.stat(), dst.stat()
        if a.st_size == b.st_size and int(a.st_mtime) == int(b.st_mtime):
            return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)
    return True


def main_txt(folder: Path) -> tuple[Path, dict] | None:
    """The song file of a folder: like StarDex (library, PS4 build) the first .txt by name that is a song
    (folders may hold variants such as "*_BPMfix.txt"; only one goes to the MiSTer, else it lists the song twice)."""
    txts = song_txts(folder)
    return txts[0] if txts else None


def convert(src: Path, out: Path, lufs: float | None = None, force: bool = False, log=print,
            progress=None, cancelled=None, txt: Path | None = None, media: Path | None = None) -> dict:
    """Convert one UltraStar folder into out (the song's own folder); txt = the song file (default main_txt),
    media = folder of the audio/video files if not the .txt folder (SingStar songs converted by ss_to_us.py).
    Returns
    {"files": [relative paths to transfer], "notes": [...], "warnings": [...]}. Raises SongError if the song
    cannot play on the MiSTer (no audio, invalid name, ffmpeg error) and Cancelled."""
    if txt:
        h = header(txt)
        txts = [(txt, h)] if h else []
    else:
        txts = [main_txt(src)] if main_txt(src) else []
    if not txts:
        raise SongError("keine UltraStar-.txt mit #BPM im Ordner")
    out.mkdir(parents=True, exist_ok=True)
    side_p = out / SIDECAR
    try:
        side = json.loads(side_p.read_text("utf-8")) if side_p.exists() and not force else {}
    except ValueError:
        side = {}
    if side.get("version") != FORMAT_VERSION:
        side = {}
    new_side = {"version": FORMAT_VERSION}
    files, notes, warnings = [], [], []

    def want(rel: str):
        pr = name_problem(rel)
        if pr:
            raise SongError(pr)
        if rel not in files:
            files.append(rel)

    jobs = []  # (kind, src path, rel output, args builder)
    for t, h in txts:
        want(t.name)
        if _copy(t, out / t.name):
            notes.append(f"{t.name} kopiert")
        aref = h.get("AUDIO") or h.get("MP3", "")
        a = resolve(media or src, aref)
        if not a:
            raise SongError(f"Audiodatei „{aref}“ nicht gefunden" if aref else "kein #AUDIO/#MP3 in der .txt")
        ext = Path(aref).suffix.lower()
        codec = audio_codec(a)
        ogg = ogg_problem(a) if ext == ".ogg" else ""
        if lufs is None and ext in AUDIO_OK and codec == AUDIO_OK[ext] and not ogg:
            want(aref.replace("\\", "/"))
            if _copy(a, out / aref):
                notes.append(f"Audio {Path(aref).name} kopiert")
        else:
            rel = mister_name(aref, ".ogg")
            want(rel)
            why = ("normalisiert" if lufs is not None else f"{ogg} → reines Ogg Vorbis" if ogg
                   else f"{codec or ext.lstrip('.') or '?'} → Ogg Vorbis")
            import loudness  # its revision in the sidecar: a better matching converts the audio again
            jobs.append(("audio", a, rel, {"lufs": lufs, **({"rev": loudness.REV} if lufs is not None else {})}, why))
        vref = h.get("VIDEO", "")
        if vref:
            v = resolve(media or src, vref)
            if not v:
                warnings.append(f"Video „{vref}“ nicht gefunden – StarCore zeigt stattdessen den Visualizer")
            else:
                rel = mister_name(vref, ".mpg")
                want(rel)
                jobs.append(("video", v, rel, VIDEO_OPTS, "MPEG-1 640×360"))
    seen = set()
    for kind, s, rel, opts, why in jobs:
        if rel in seen:
            continue
        seen.add(rel)
        dst = out / rel
        new_side[rel] = opts
        if _fresh(dst, s, side, rel, opts):
            notes.append(f"{PurePosixPath(rel).name} aktuell")
            continue
        total = duration(s)
        label = "Audio" if kind == "audio" else "Video"
        log(f"{label}: {s.name} → {PurePosixPath(rel).name} ({why})")
        args = audio_cmd(s, dst, opts["lufs"]) if kind == "audio" else video_cmd(s, dst)
        ffmpeg(args, dst, total, (lambda f, l=label: progress(l, f)) if progress else None, cancelled)
        notes.append(f"{PurePosixPath(rel).name} erzeugt")
    for rel in files:
        if rel.endswith(SUFFIX + ".mpg"):
            pr = check_video(out / rel)
            if pr:
                raise SongError(f"{PurePosixPath(rel).name} ungültig: {pr}")
    # remove what no longer belongs to the song (e.g. old .mister.ogg after switching normalisation off)
    keep = {PurePosixPath(r).parts[0].lower() for r in files} | {SIDECAR.lower()}
    for p in out.iterdir():
        if p.name.lower() not in keep:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    side_p.write_text(json.dumps(new_side, indent=1), "utf-8")
    return {"files": files, "notes": notes, "warnings": warnings}


# ---------------------------------------------------------------- CLI
def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("convert")
    c.add_argument("src", nargs="+", help="UltraStar song folders")
    c.add_argument("--out", required=True, help="output root; one folder per song")
    c.add_argument("--normalize", type=float, metavar="LUFS")
    c.add_argument("--force", action="store_true")
    k = sub.add_parser("check")
    k.add_argument("dirs", nargs="+")
    a = ap.parse_args(argv)
    bad = 0
    if a.cmd == "convert":
        for s in map(Path, a.src):
            dst = Path(a.out) / safe_name(s.name)
            try:
                r = convert(s, dst, a.normalize, a.force)
                print(f"OK   {s.name}: " + ", ".join(r["notes"] + r["warnings"]))
            except SongError as e:
                bad += 1
                print(f"FAIL {s.name}: {e}")
        return 1 if bad else 0
    for d in map(Path, a.dirs):
        folders = [d] if song_txts(d) else [x for x in sorted(d.iterdir()) if x.is_dir()]
        for f in folders:
            probs = check_folder(f)
            bad += bool(probs)
            print(("BAD " if probs else "OK  ") + f.name + (": " + "; ".join(probs) if probs else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
