"""UltraStar inbox: song folders that are put into <library>/quellen/eingang (by Song Studio, a download, by hand)
are checked here and moved into the UltraStar folder on request.

  scan(cfg, known)          what is in the inbox: per song the files the converter will use, the SingStar genre and
                            performer type, notes, problems, and whether it replaces a song of the library
  take(cfg, known, ids)     move the songs into the UltraStar folder; a song that is already there ("#ARTIST - #TITLE"
                            of its .txt, as song_ids.json) is replaced: its old folder goes to the backups, the song
                            keeps its id, and its built versions show as outdated (sources.stale: source changed)

Accepted: a song folder, a folder of song folders (one level) and .zip files (unpacked on scan, the .zip then goes to
_erledigt/). Folders starting with "_" are left alone. Nothing here builds or transfers; app.py does that if asked.
"""
import re
import shutil
import time
import zipfile
from pathlib import Path

import library
import store
import us_to_ps4 as us  # tools/, on sys.path via library

AUDIO = (".mp3", ".ogg", ".m4a", ".wav", ".flac")
VIDEO = (".mp4", ".mkv", ".avi", ".webm", ".mov", ".m4v")
IMAGE = (".jpg", ".jpeg", ".png")
FOLDER_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
SETTLE = 10  # seconds without a change before a folder counts as finished (Song Studio may still be copying)
DONE = "_erledigt"
PERFORMER = {"MALE_SOLO": "Sänger", "FEMALE_SOLO": "Sängerin", "MIXED_GROUP": "gemischte Gruppe",
             "MALE_GROUP": "Männergruppe", "FEMALE_GROUP": "Frauengruppe"}


def inbox_dir(cfg: dict) -> Path:
    """<library>/quellen/eingang (settings: Speicherorte); old setups without a library: next to the UltraStar folder."""
    p = cfg.get("ultrastar_inbox")
    p = library.path(p) if p else library.path(cfg["ultrastar_dir"]).parent / "eingang"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _song_txt(folder: Path) -> Path | None:
    """The song's .txt (the one with #TITLE; license or readme files lie next to it sometimes)."""
    for t in sorted(folder.glob("*.txt")):
        try:
            if "#TITLE" in us.read_txt(t)[:4000].upper():
                return t
        except OSError:
            pass
    return None


def _unzip(box: Path):
    for z in sorted(box.glob("*.zip")):
        dst = box / z.stem
        if dst.exists():
            continue
        try:
            with zipfile.ZipFile(z) as f:
                f.extractall(dst)  # extractall drops absolute paths and ".." of the member names
        except (zipfile.BadZipFile, OSError):
            continue  # still being written or broken: shown again on the next scan
        (box / DONE).mkdir(exist_ok=True)
        shutil.move(str(z), str(box / DONE / z.name))


def _song_dirs(box: Path) -> list[Path]:
    out = []
    for d in sorted(p for p in box.iterdir() if p.is_dir() and not p.name.startswith("_")):
        if _song_txt(d):
            out.append(d)
            continue
        subs = [s for s in sorted(d.iterdir()) if s.is_dir() and _song_txt(s)]
        out += subs or [d]  # a folder without any song is listed too, with its problem
    return out


def folder_name(artist: str, title: str) -> str:
    return FOLDER_FORBIDDEN.sub("", f"{artist} - {title}").strip(" .")


def _newest(folder: Path) -> float:
    return max((p.stat().st_mtime for p in folder.rglob("*")), default=folder.stat().st_mtime)


def check(folder: Path, box: Path, known: dict) -> dict:
    """One inbox song. known: {"#ARTIST - #TITLE": {"id", "folder"}} of the library."""
    e = {"id": folder.relative_to(box).as_posix(), "path": str(folder), "errors": [], "warnings": []}
    if time.time() - _newest(folder) < SETTLE:
        e["busy"] = True
        e["errors"].append("wird gerade noch geschrieben – gleich noch einmal einlesen")
    txt = _song_txt(folder)
    if not txt:
        e["errors"].append("keine UltraStar-.txt mit #TITLE gefunden")
        return e
    try:
        head, lines, duet = us.parse(txt)
    except Exception as ex:  # noqa: BLE001 - any broken file only blocks this song
        e["errors"].append(f".txt nicht lesbar: {ex}")
        return e
    artist, title = head.get("ARTIST", ""), head.get("TITLE", "")
    e.update(artist=artist, title=title, txt=txt.name, duet=duet, language=head.get("LANGUAGE", ""),
             year=head.get("YEAR", ""))
    if not artist or not title:
        e["errors"].append("#ARTIST oder #TITLE fehlt")
    if not head.get("BPM"):
        e["errors"].append("#BPM fehlt")
    audio = us.find_file(folder, head.get("MP3") or head.get("AUDIO"), AUDIO,
                         avoid=(head.get("VOCALS"), head.get("INSTRUMENTAL")))
    named = head.get("MP3") or head.get("AUDIO")
    e["audio"] = audio.name if audio else None
    if not audio:
        e["errors"].append("keine Audiodatei")
    elif named and audio.name.translate(us.TYPOGRAPHY).casefold() != named.casefold():
        e["warnings"].append(f"#MP3 „{named}“ nicht gefunden – verwendet wird „{audio.name}“")
    video = us.find_file(folder, head.get("VIDEO"), VIDEO)
    cover = us.find_file(folder, head.get("COVER"), IMAGE)
    e["video"], e["cover"] = video and video.name, cover and cover.name
    if not video:
        e["warnings"].append("kein Video – SingStar zeigt dann das Cover")
    e["genre"] = head.get("GENRE", "")
    e["singstar_genre"] = us.singstar_genre(e["genre"])
    perf = head.get("PERFORMANCETYPE", "").strip().upper().replace(" ", "_")
    e["performer"] = PERFORMER.get(perf)
    if not e["performer"]:
        e["warnings"].append("„Wer singt?“ (#PERFORMANCETYPE) fehlt – gilt als Sänger")
    kinds = [n["kind"] for line in lines for n in line]
    e["notes"] = {"all": len(kinds), "golden": sum(k in "*G" for k in kinds), "rap": sum(k in "RG" for k in kinds),
                  "freestyle": kinds.count("F")}
    if not kinds:
        e["errors"].append("keine Noten")
    if duet:
        e["warnings"].append("Duett: PS4-Paket noch nicht möglich (PS3 und MiSTer schon)")
    key = f"{artist} - {title}"
    if key in known:
        e["replaces"] = known[key]
    e["target"] = Path(known[key]["folder"]).name if key in known else folder_name(artist, title)
    e["ok"] = not e["errors"]
    return e


def scan(cfg: dict, known: dict) -> dict:
    box = inbox_dir(cfg)
    _unzip(box)
    return {"dir": str(box), "songs": [check(d, box, known) for d in _song_dirs(box)]}


def take(cfg: dict, known: dict, ids: list[str]) -> list[dict]:
    """Move the chosen inbox songs into the UltraStar folder. -> [{"id", "folder", "replaced": song id or None}]
    (songs with problems are skipped: "error")."""
    box, root = inbox_dir(cfg), library.path(cfg["ultrastar_dir"])
    out = []
    for i in ids:
        src = (box / i).resolve()
        if box.resolve() not in src.parents or not src.is_dir():
            out.append({"id": i, "error": "nicht im Eingang"})
            continue
        e = check(src, box.resolve(), known)
        if not e["ok"]:
            out.append({"id": i, "error": "; ".join(e["errors"])})
            continue
        old = e.get("replaces")
        dst = Path(old["folder"]) if old and Path(old["folder"]).is_dir() else root / e["target"]
        if dst.exists():  # the old version (or a foreign folder of that name) goes to the backups
            bdir = store.backups() / "ultrastar"
            bdir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(dst), str(bdir / f"{dst.name}_vor-Import_{time.strftime('%Y%m%d-%H%M%S')}"))
        shutil.move(str(src), str(dst))
        parent = src.parent
        if parent != box.resolve() and not any(parent.iterdir()):
            parent.rmdir()  # the emptied folder of a song collection
        store.log("import", f"{e['artist']} – {e['title']}: aus dem Eingang übernommen"
                            + (" (ersetzt die bisherige Fassung)" if old else ""))
        out.append({"id": i, "folder": dst.name, "replaced": old["id"] if old else None, "duet": e["duet"]})
    return out
