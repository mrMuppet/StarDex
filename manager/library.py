"""PC-side song library: merges UltraStar folders, the PS3 library export and the PS2 disc songs by PS4 song id.

The PS4 id is the common key: official ids are the same on PS2/PS3/PS4, own PS3 songs 600xx become 45xxx
(tools/songid.ps4_id), UltraStar songs have their id in song_ids.json.
"""
import json
import os
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import local_config  # noqa: E402
import songid  # noqa: E402

import editions  # noqa: E402
import quality  # noqa: E402

NS = "{http://www.singstargame.com}"
SOURCE_ORDER = ("ultrastar", "ps3disc", "ps3lib", "ps2", "ps4pkg")  # preferred package source (disc video > Toolbox export)
DATA = Path(__file__).parent / "data"


def ps2_index(cfg: dict, force: bool = False) -> list[dict]:
    """All songs on the extracted PS2 discs (batch_ps2.candidates, incl. skip reasons), cached until the set
    of disc folders changes (a scan reads every disc, ~1 min)."""
    root = path(cfg.get("ps2_root") or "ps2")
    if not root.is_dir():
        return []
    sig = [str(root)] + sorted(d.name for d in root.iterdir() if d.is_dir())  # folder moved: paths in the rows change
    cache = DATA / "ps2_index.json"
    if cache.exists() and not force:
        c = json.loads(cache.read_text("utf-8"))
        if c.get("sig") == sig:
            return c["rows"]
    import batch_ps2
    batch_ps2.PS2_ROOT, batch_ps2.EXPORT = root, path(cfg["ps3_export_dir"])
    rows = [{k: r[k] for k in ("id", "artist", "title", "disc", "skip", "iso", "lang") if k in r}
            for r in batch_ps2.candidates()]
    DATA.mkdir(exist_ok=True)
    cache.write_text(json.dumps({"sig": sig, "rows": rows}, ensure_ascii=False), "utf-8")
    return rows


def ps3_discs(cfg: dict) -> list[dict]:
    """Imported PS3 discs (tools/disc_import.py): <ps3_imports>/<Disc>/export + disc.json."""
    root = path(cfg.get("ps3_imports") or "imports/ps3")
    dirs = sorted(root.iterdir()) if root.is_dir() else []
    console = path(cfg["console_imports"]) / "PS3"  # songs taken over from the PS3 (pull.py)
    out = []
    for d in dirs + ([console] if console.is_dir() else []):
        if (d / "export" / "songs_4_0.xml").exists():
            info = json.loads((d / "disc.json").read_text("utf-8")) if (d / "disc.json").exists() else {}
            out.append({"dir": d / "export", "name": info.get("edition") or d.name, "info": info})
    return out


PATH_KEYS = local_config.SOURCE_KEYS  # source folders (settings "Speicherorte")
PKG_SUBDIRS = local_config.PKG_SUBDIRS_OLD  # old layout; with a library folder: local_config.PKG_SUBDIRS


def load_config() -> dict:
    """config.json + the storage folders (tools/local_config.storage: library folder or the old single folders).
    On the first start config.json is created from config.example.json (folders under songs/ in the project)."""
    cfg_p = Path(__file__).parent / "config.json"
    if not cfg_p.exists():
        cfg_p.write_text((Path(__file__).parent / "config.example.json").read_text("utf-8"), "utf-8")
        for k in PATH_KEYS:
            path(json.loads(cfg_p.read_text("utf-8"))[k]).mkdir(parents=True, exist_ok=True)
    cfg = json.loads(cfg_p.read_text("utf-8"))
    st = local_config.storage()
    for k in PATH_KEYS:
        if st.get(k):
            cfg[k] = str(st[k])
    cfg["library_root"] = str(st["root"]) if st["root"] else None
    cfg["song_ids"] = str(local_config.data_file("song_ids"))  # library data: <library>/stardex/
    cfg["ps2_choice"] = str(local_config.data_file("ps2_choice"))
    cfg["external"] = {k: str(v) for k, v in st["external"].items()}
    cfg["pkg_root"] = str(st["pkg_root"])
    cfg["pkg_dirs"] = {k: str(Path(cfg["pkg_root"]) / v) for k, v in st["pkg_subdirs"].items()}
    cfg["pkg_dirs"]["ps4pkg"] = str(path(cfg["console_imports"]) / "PS4")  # packages taken over from the PS4
    return cfg


def path(cfg_value: str) -> Path:
    p = Path(cfg_value)
    return p if p.is_absolute() else ROOT / p


def song_ids(cfg: dict) -> dict:
    """song_ids.json ({"#ARTIST - #TITLE": id}); empty until the first UltraStar song gets an id."""
    p = path(cfg["song_ids"])
    return json.loads(p.read_text("utf-8")) if p.exists() else {}


def norm(text: str) -> str:
    """Comparison key for artist/title: lower case, no accents, no punctuation, no feat./version suffixes."""
    t = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"\s*[\(\[].*?[\)\]]", "", t)
    t = re.sub(r"\b(feat|ft|featuring)\b.*", "", t)
    return re.sub(r"[^a-z0-9]+", "", t)


VERSION_WORDS = re.compile(r"\b(unplugged|live|reprise|acoustic|akustik|\w*mix)\b")
PLAIN_MIX = re.compile(r"\b(original|radio|single|album)\s+mix\b")


def version_tag(title: str) -> str:
    """Recording that is no duplicate of the plain song: "(MTV Unplugged)" -> "unplugged", "(Live Session)" -> "live",
    "(Orange Mix)" -> "orangemix" (remixes by name), "(Album Version)" -> "". Only brackets and " - Live" endings
    count, so "Live Is Life" stays a plain title."""
    tags = set()
    for part in re.findall(r"[\(\[](.*?)[\)\]]", title.lower()) + re.split(r"\s[-–]\s", title.lower())[1:]:
        for w in VERSION_WORDS.findall(PLAIN_MIX.sub("", part)):
            tags.add(re.sub(r"[^a-z0-9]+", "", part) if w.endswith("mix") else "acoustic" if w == "akustik" else w)
    return "+".join(sorted(tags))


def dupe_key(s: dict) -> str:
    """Songs with the same key are duplicates; the decision is stored under it. Plain songs: same as s["key"]."""
    tag = version_tag(s["title"])
    return s["key"] + (f"|{tag}" if tag else "")


def ps3_id_for(ps4: int) -> int:
    """Inverse of songid.ps4_id for own songs (45xxx on the PS4 <-> 60xxx on the PS3, as tools/to_ps3.py)."""
    return ps4 - songid.CUSTOM_BASE + 60000 if ps4 >= songid.CUSTOM_BASE else ps4


TYPOGRAPHY = str.maketrans({"’": "'", "‘": "'", "´": "'", "`": "'", "“": '"', "”": '"',
                            "„": '"', "–": "-", "—": "-", "…": "...", " ": " "})  # as us_to_ps4.read_txt


def read_text(p: Path) -> str:
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc).translate(TYPOGRAPHY)
        except UnicodeDecodeError:
            pass
    return raw.decode("latin-1").translate(TYPOGRAPHY)


def us_header(folder: Path) -> dict:
    txts = sorted(folder.glob("*.txt"))
    if not txts:
        return {}
    head = {}
    for line in read_text(txts[0]).splitlines():
        if not line.startswith("#"):
            break
        k, _, v = line[1:].partition(":")
        head[k.strip().upper()] = v.strip()
    return head


def library_txt(folder: Path) -> str:
    txts = sorted(folder.glob("*.txt"))
    return read_text(txts[0]) if txts else ""


def parse_songs_xml(data: bytes) -> dict[int, dict]:
    """songs_*.xml (PS3 export or PS3 console) -> {ps3 id: {artist, title, gamever}}."""
    out = {}
    for s in ET.fromstring(data).iter(NS + "SONG"):
        sid = int(s.get("ID"))
        out[sid] = {"title": (s.findtext(NS + "TITLE") or "").strip(),
                    "artist": (s.findtext(NS + "PERFORMANCE_NAME") or "").strip(),
                    "gamever": (s.findtext(NS + "ORIG_GAMEVER") or "").strip(),
                    "type": s.get("PERFORMANCE_TYPE", "")}
        v = s.find(NS + "VIDEO")
        if v is not None and v.get("HEIGHT"):
            out[sid]["size"] = f'{v.get("WIDTH")}x{v.get("HEIGHT")}'
            out[sid]["length"] = float(v.get("LENGTH") or 0)
        g = s.find(NS + "INFO")
        if g is not None:
            out[sid]["genres"] = [x.text for x in g.findall(NS + "GENRE") if x.text]
            out[sid]["year"] = (g.findtext(NS + "RELEASE_DATE") or "")[:4]
            out[sid]["language"] = g.findtext(NS + "VOXLANGUAGE") or ""
    return out


def pkg_index(cfg: dict) -> dict[str, dict[int, dict]]:
    """{source: {ps4 id: {file, mb, report}}} from the batch output folders."""
    out = {}
    for src, d in cfg["pkg_dirs"].items():
        d = path(d)
        reports = {}
        if (d / "report.json").exists():
            for r in json.loads((d / "report.json").read_text("utf-8", errors="replace")):
                if r.get("label"):
                    reports[r["label"]] = r
        pk = {}
        try:  # scandir: on Windows the listing already carries the sizes (no extra access per file on Q:)
            entries = list(os.scandir(d / "pkgs"))
        except OSError:
            entries = []
        for e in entries:
            if not (e.name.endswith(".pkg") and "-CUSA00033_" in e.name):
                continue
            label = e.name[:-4].split("-")[-1]
            try:
                sid = songid.id_from_label(label)
            except ValueError:
                continue
            pk[sid] = {"file": e.path, "label": label, "mb": round(e.stat().st_size / 2**20),
                       "report": reports.get(label, {})}
        out[src] = pk
    return out


def build(cfg: dict) -> dict[int, dict]:
    songs: dict[int, dict] = {}

    def song(sid: int, artist: str, title: str) -> dict:
        s = songs.get(sid)
        if s is None:
            s = songs[sid] = {"id": sid, "label": songid.label_for(sid) if sid > 0 else "",
                              "ps3_id": ps3_id_for(sid) if sid > 0 else None,
                              "artist": artist, "title": title, "sources": {}, "pkgs": {}, "meta": {}}
        return s

    # PS3 library export (PC copy)
    exp = path(cfg["ps3_export_dir"])
    if (exp / "songs_4_0.xml").exists():
        for ps3, m in parse_songs_xml((exp / "songs_4_0.xml").read_bytes()).items():
            s = song(songid.ps4_id(ps3), m["artist"], m["title"])
            s["ps3_id"] = ps3
            s["sources"]["ps3lib"] = {"id": ps3, "gamever": m["gamever"], "dir": str(exp / str(ps3))}
            s["meta"].setdefault("type", m["type"])
            if m["gamever"]:
                s["meta"]["origin"] = m["gamever"]
            for k in ("size", "year", "language"):
                if m.get(k):
                    s["meta"].setdefault(k, m[k])
            if m.get("genres"):
                s["meta"].setdefault("genre", ", ".join(m["genres"]))

    # imported PS3 discs (original disc video, preferred over the Toolbox export)
    disc_editions: dict[int, list[str]] = {}
    for disc in ps3_discs(cfg):
        for ps3, m in parse_songs_xml((disc["dir"] / "songs_4_0.xml").read_bytes()).items():
            if not (disc["dir"] / str(ps3)).is_dir():
                continue  # listed on the disc but media on another disc (disc swap)
            s = song(songid.ps4_id(ps3), m["artist"], m["title"])
            s["ps3_id"] = ps3
            s["sources"].setdefault("ps3disc", {"id": ps3, "dir": str(disc["dir"] / str(ps3)),
                                                "export": str(disc["dir"]), "disc": disc["name"]})
            disc_editions.setdefault(s["id"], []).append(disc["name"])
            for k in ("size", "year", "language"):
                if m.get(k):
                    s["meta"].setdefault(k, m[k])
            if m.get("genres"):
                s["meta"].setdefault("genre", ", ".join(m["genres"]))

    # packages taken over from the PS4 (pull.py): unpacked PS4 pack folders
    for prod in sorted((path(cfg["console_imports"]) / "PS4" / "packs").glob("*/uroot/Prod_Sku_*")):
        sx = next(iter(sorted(prod.glob("songs_*.xml"))), None)
        if not sx:
            continue
        for m in re.finditer(r'<SONG ID="(\d+)".*?</SONG>', sx.read_text("utf-8", errors="replace"), re.S):
            t = re.search(r"<TITLE>(.*?)</TITLE>", m.group(0), re.S)
            a = re.search(r"<PERFORMANCE_NAME>(.*?)</PERFORMANCE_NAME>", m.group(0), re.S)
            s = song(int(m.group(1)), a.group(1) if a else "?", t.group(1) if t else "?")
            s["sources"]["ps4pkg"] = {"pack": str(prod), "id": int(m.group(1))}
            disc_editions.setdefault(s["id"], []).append("von der PS4 übernommen")

    # PS2 discs (all songs; skipped ones only as edition info)
    meta2 = {r["id"]: r for r in json.loads(path(cfg["ps2_choice"]).read_text("utf-8"))}         if path(cfg["ps2_choice"]).exists() else {}
    for r in ps2_index(cfg):
        disc = re.sub(r"\s*\((Germany|Europe|Europe, Australia|v[\d.]+)\)", "", r["disc"]).strip() + " (PS2)"
        disc_editions.setdefault(r["id"], []).append(disc)
        if r.get("skip") and r["id"] not in songs:
            continue
        s = song(r["id"], r["artist"], r["title"])
        s["sources"]["ps2"] = {"disc": r["disc"], "iso": r.get("iso"), "lang": r.get("lang", "EN"),
                               **({"skip": r["skip"]} if r.get("skip") else {})}
        for k in ("year", "genre", "type"):
            if meta2.get(r["id"], {}).get(k):
                s["meta"].setdefault(k, meta2[r["id"]][k])

    # UltraStar (wins for artist/title spelling)
    # song_ids.json is keyed by "#ARTIST - #TITLE" of the .txt, not by folder name
    ids = song_ids(cfg)
    us = path(cfg["ultrastar_dir"])
    folders = {}
    for folder in sorted(p for p in us.iterdir() if p.is_dir()) if us.is_dir() else []:
        h = us_header(folder)
        folders[f"{h.get('ARTIST', '')} - {h.get('TITLE', '')}"] = (folder, h)
    new_id = 0
    for name in list(ids) + [k for k in folders if k not in ids]:
        folder, h = folders.get(name, (us / name, {}))
        if name in ids:
            sid = ids[name]
        else:  # folder not converted yet: temporary negative id
            new_id -= 1
            sid = new_id
        artist, _, title = name.partition(" - ")
        s = song(sid, artist, title)
        s["artist"], s["title"] = artist, title
        src = {"folder": str(folder), "exists": folder.is_dir(), "name": name}
        if sid < 0:
            s["label"], s["ps3_id"] = "", None
            src["new"] = True
            src["duet"] = bool(h) and any(x in library_txt(folder) for x in ("\nP1", "\nP 1"))
        if folder.is_dir():
            covers = sorted((p for p in folder.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png")),
                            key=lambda p: ("[co]" not in p.name.lower() and "cover" not in p.name.lower(), p.name))
            if covers:
                src["cover"] = str(covers[0])
            for k, mk in (("YEAR", "year"), ("GENRE", "genre"), ("LANGUAGE", "language")):
                if h.get(k):
                    s["meta"][mk] = h[k]
            if h.get("VIDEO"):
                src["video"] = str(folder / h["VIDEO"])
            if h.get("AUDIO") or h.get("MP3"):
                src["audio"] = str(folder / (h.get("AUDIO") or h["MP3"]))
            txt = sorted(folder.glob("*.txt"))
            if txt:
                src["txt"] = str(txt[0])
            if (folder / "usdb.json").exists():  # quality info from USDB (manager/usdbinfo.py)
                try:
                    s["usdb"] = json.loads((folder / "usdb.json").read_text("utf-8"))
                except ValueError:
                    pass
        s["sources"]["ultrastar"] = src

    # built PS4 packages
    for src, pk in pkg_index(cfg).items():
        for sid, p in pk.items():
            if sid in songs:
                songs[sid]["pkgs"][src] = p
            else:
                s = song(sid, "?", p["report"].get("song", p["label"]))
                s["pkgs"][src] = p

    # preferred package + duplicate hints (same artist/title under different ids)
    import sources  # one rule for the master source of every target (manager/sources.py)
    chosen = sources.choices()
    by_key: dict[str, list[int]] = {}
    names: dict[str, set[int]] = {}
    for s in songs.values():
        s["master"], s["master_chosen"] = sources.master(s, chosen)
        s["pkg"] = sources.pick_pkg(s)
        s["key"] = norm(s["artist"]) + "|" + norm(s["title"])
        s["dupe_key"] = dupe_key(s)
        if s["id"] > 0:  # new (unconverted) UltraStar folders have no stable id yet
            by_key.setdefault(s["dupe_key"], []).append(s["id"])
            names.setdefault(s["key"], set()).add(s["id"])
    for s in songs.values():
        s["dupes"] = [i for i in by_key.get(s["dupe_key"], []) if i != s["id"]]
        # also other versions: folder names on the MiSTer carry the id then (mister.folder_name, keep stable)
        s["namesakes"] = bool(names.get(s["key"], set()) - {s["id"]})
    ed = editions.load()
    for s in songs.values():
        s["editions"] = list(ed.get(s["id"], []))
        for e in disc_editions.get(s["id"], []):
            if e not in s["editions"] and not any(x.startswith("unbekannt") for x in [e]):
                s["editions"].append(e)
        if len(s["editions"]) > 1:
            s["editions"] = [e for e in s["editions"] if not e.startswith("unbekannt")]
        s["issues"] = quality.issues(s)
    mark_duets(songs)
    sources.formats_all(songs)
    return songs


def _us_duet(txt: Path) -> bool:
    t = read_text(txt)
    return bool(re.search(r"^P ?1\s*$", t, re.M) and re.search(r"^P ?2\s*$", t, re.M))


def mark_duets(songs: dict[int, dict]):
    """s["duet"] = True for real duets with two different voices: UltraStar P1/P2 or a SingStar melody with two
    <TRACK>s (a single track split into Solo 1/Solo 2 is SingStar's alternating mode, one voice). None = unknown
    (PS2 songs: melody only inside the disc image). Cached by file and modification time (data/duet_cache.json)."""
    import ss_to_us
    cache_p = DATA / "duet_cache.json"
    try:
        cache = json.loads(cache_p.read_text("utf-8"))
    except (OSError, ValueError):
        cache = {}
    new = {}

    def check(p: Path, fn) -> bool | None:
        try:
            mt = p.stat().st_mtime
        except OSError:
            return None
        hit = cache.get(str(p))
        if hit and hit[0] == mt:
            new[str(p)] = hit
            return hit[1]
        try:
            v = fn(p)
        except Exception:  # noqa: BLE001  unreadable file: unknown
            return None
        new[str(p)] = [mt, v]
        return v

    def melody(d: Path) -> Path | None:
        for n in ("melody_1.xml", "melody_4.xml", "melody.xml"):
            if (d / n).exists():
                return d / n
        return None

    discs = {}

    def ps2_duet(root: Path, sid: int) -> bool | None:
        """PS2 disc (extracted folder): melody from PACK_EE.PAK or EE/export."""
        pak = root / "PACK_EE.PAK"
        stamp = root / "PACK_EE.PAK" if pak.exists() else root
        key = f"{root}#{sid}"
        try:
            mt = stamp.stat().st_mtime
        except OSError:
            return None
        hit = cache.get(key)
        if hit and hit[0] == mt:
            new[key] = hit
            return hit[1]
        try:
            import ps2_to_ps4
            if root not in discs:
                discs[root] = ps2_to_ps4.Disc(root)
            v = ss_to_us.is_duet(ps2_to_ps4.read_melody(discs[root].ee_file(sid, r"melody[_\d]*\.xml")))
        except Exception:  # noqa: BLE001
            return None
        new[key] = [mt, v]
        return v

    for s in songs.values():
        src, duet = s["sources"], None
        us = src.get("ultrastar", {})
        if us.get("txt"):
            duet = check(Path(us["txt"]), _us_duet)
        else:
            dirs = [Path(src[k]["dir"]) for k in ("ps3disc", "ps3lib") if src.get(k, {}).get("dir")]
            if src.get("ps4pkg"):
                dirs.append(Path(src["ps4pkg"]["pack"]) / str(src["ps4pkg"]["id"]))
            for d in dirs:
                m = melody(d)
                if m:
                    duet = check(m, lambda p: ss_to_us.is_duet(ss_to_us.read_melody(p)))
                    break
            if duet is None and src.get("ps2", {}).get("iso"):
                duet = ps2_duet(Path(src["ps2"]["iso"]), s["id"])
        s["duet"] = duet
    if new != cache:
        DATA.mkdir(exist_ok=True)
        cache_p.write_text(json.dumps(new), "utf-8")
