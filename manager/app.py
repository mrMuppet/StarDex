"""StarDex: local web app (http://127.0.0.1:5077) for the PC song library and the PS3/PS4.

  python manager/app.py            (or manager/start.bat)
"""
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import subprocess
import time
import webbrowser
from pathlib import Path

if sys.platform == "win32":
    # The manager runs without a console (start menu / pythonw): every child program (ping, ffmpeg, converters,
    # PkgTool …) would otherwise pop up its own console window. subprocess.run & co. all go through Popen.
    # Children must be console programs with a hidden console (CREATE_NO_WINDOW) so that their own children
    # (to_ps3.py -> us_to_ps4.py -> ffmpeg) inherit it; a pythonw child has none and each ffmpeg opens a window.
    if sys.executable.lower().endswith("pythonw.exe"):
        _py = Path(sys.executable).with_name("python.exe")
        if _py.exists():
            sys.executable = str(_py)
    class _NoWindowPopen(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
            super().__init__(*args, **kwargs)
    subprocess.Popen = _NoWindowPopen

from flask import Flask, abort, jsonify, request, send_file

import consoles
import covers
import discpack
import startpatch
import editions
import inbox
import library
import lyrics
import mediacheck
import mister
import ps3versions
import engine
import ps4names
import pull
import ps3write
import sources
import storage
import store
import sync
import usdb
import userdata
import usdbdl
import usdbinfo
import usdbupdates
import versions
import video_profiles  # tools/, on sys.path via library

app = Flask(__name__, static_folder=None)
storage.adopt_on_start()  # library data still in manager/data -> <library>/stardex (once)
cfg = library.load_config()
state = {"songs": None, "built": 0}
lock = threading.Lock()


def settings_apply():
    """(Re)load config.json + settings: hosts and storage folders."""
    new = library.load_config()
    cfg.clear()
    cfg.update(new)
    st = store.load("settings", {})
    cfg["consoles"] = consoles.migrate(new, st)
    editions.PS2_ROOT = library.path(cfg["ps2_root"])  # module constant, read at import
    versions.apply_env()  # loudness / video size of the built versions, read by the converters
    # vocal separation for the vocal reduction (ADRS): read by us_to_ps4.py / ps2_to_ps4.py in every build
    os.environ["SINGSTAR_ADRS"] = st.get("adrs", "full")


def songs() -> dict[int, dict]:
    with lock:
        if state["songs"] is None:
            state["songs"], state["built"] = library.build(cfg), time.time()
            # measure new videos in the background; reload once something new is known (mediacheck.py)
            mediacheck.warm(state["songs"], done=lambda: threading.Thread(target=reload_pc, daemon=True).start())
        return state["songs"]


def reload_pc():
    with lock:
        state["songs"] = None
        engine.clear_cache()
    songs()


def song_or_404(sid: int) -> dict:
    s = songs().get(sid)
    if not s:
        abort(404)
    return s


def decisions() -> dict:
    return store.load("decisions", {"dupes": {}})


def open_issues(s: dict, dec: dict) -> list[dict]:
    """Problem list without the duplicate hint once the group is decided (dec = decisions()["dupes"])."""
    return [i for i in s["issues"] if i["code"] != "dupe" or dec.get(s["dupe_key"]) is None]


def ps3_of(ps4: int) -> int:
    """Inverse of songid.ps4_id: own songs 45xxx (PS4) -> 60xxx (PS3), official ids stay."""
    return 60000 + (ps4 - library.songid.CUSTOM_BASE) if ps4 >= library.songid.CUSTOM_BASE else ps4


def console_state() -> list[tuple[dict, dict]]:
    """(console, last scan) for every enabled console that was read at least once."""
    out = []
    for c in consoles.active(cfg):
        d = consoles.load(c["id"])
        if d:
            out.append((c, d))
    return out


def console_ids() -> list[str]:
    return [c["id"] for c in consoles.all_consoles(cfg)]


def merged() -> list[dict]:
    """Library rows. row["on"] = {console id: "installed"|"pending"|"no" (PS4) / "yes"|"no" (PS3)} for every enabled
    console that was read; songs that are only on consoles get rows with only_on = [console ids]."""
    cons = console_state()
    ps4s = [(c["id"], {int(k) for k in d["installed"]}, set(d["pending"])) for c, d in cons if c["type"] == "ps4"]
    disc = {c["id"]: discpack.state(c["id"]) for c, _ in cons if c["type"] == "ps4" and c.get("install") == "disc"}
    disc = {cid: (set(st["uploaded"]), set(st["songs"])) for cid, st in disc.items()}
    ps3s = [(c["id"], set(d["dirs"])) for c, d in cons if c["type"] == "ps3"]
    misters = [(c["id"], set(d["folders"]), store.load(f"mister_{c['id']}", {})) for c, d in cons
               if c["type"] == "mister"]
    dec = decisions()["dupes"]
    wished = {library.norm(w["artist"]) + "|" + library.norm(w["title"]) for w in store.load("wishlist", [])}
    out, seen_ps3 = [], set()
    user = userdata.per_song(console_ids())
    for s in songs().values():
        row = {k: s[k] for k in ("id", "ps3_id", "label", "artist", "title", "meta", "dupes", "dupe_key",
                                 "editions")}
        row["issues"] = open_issues(s, dec)
        row["sources"] = sorted(s["sources"])
        row["duet"] = s.get("duet")
        row["cover"] = covers.available(s)
        row["cover_v"] = cover_version(s) if row["cover"] else ""
        row["new"] = s["id"] < 0
        p = s["pkg"]
        row["pkg"] = {"source": p["source"], "mb": p["mb"], "name": Path(p["file"]).name} if p else None
        keep = dec.get(s["dupe_key"])
        row["dupe_state"] = None if not s["dupes"] else ("undecided" if keep is None else
                                                         "both" if keep == "both" else
                                                         "keep" if keep == s["id"] else "remove")
        row["wished"] = s["key"] in wished
        row["ps3src"] = ps3write.ps3_source(s)
        row["user"] = user.get(s["id"])
        u = s.get("usdb")
        row["usdb"] = {k: u.get(k) for k in ("id", "rating", "votes", "songcheck", "golden")} if u else None
        if u and u.get("update"):
            row["usdb"]["update"] = True
        on = {}
        for cid, inst, pend in ps4s:
            on[cid] = ("installed" if s["id"] in inst
                       else "pending" if p and Path(p["file"]).name in pend else "no")
            if cid in disc and on[cid] != "installed":  # songs without PKG (disc pack in download0)
                up, want = disc[cid]
                on[cid] = ("disc" if s["id"] in up and s["id"] in want else "queued" if s["id"] in want
                           else "leaving" if s["id"] in up else "no")
        if s["ps3_id"]:
            seen_ps3.add(s["ps3_id"])
            for cid, dirs in ps3s:
                on[cid] = "yes" if s["ps3_id"] in dirs else "no"
        if misters:
            mname = mister.folder_name(s)
            for cid, folders, mstate in misters:
                on[cid] = ("yes" if mname in folders
                           else ("nopkg" if "ps2" in s["sources"] else "na") if not mname
                           else "failed" if mstate.get(str(s["id"]), {}).get("error") else "no")
        row["on"] = on
        row["mister"] = bool(mister.source(s))
        row["master"], row["master_chosen"] = s.get("master"), s.get("master_chosen")
        row["fmt"] = s.get("fmt")
        out.append(row)
    # songs on consoles without a song on the PC (PS4: names from the song db; PS3: from songs_4_0.xml)
    known, extra = set(songs()), {}

    def console_row(sid, ps3_id, label, artist, title, meta):
        return extra.setdefault(sid, {
            "id": sid, "ps3_id": ps3_id, "label": label, "artist": artist, "title": title, "meta": meta,
            "dupes": [], "editions": [], "issues": [], "sources": [], "cover": False, "pkg": None, "new": False,
            "dupe_state": None, "wished": False, "ps3src": None, "user": user.get(sid), "only_on": []})
    for c, d in cons:
        if c["type"] == "ps4":
            names = ps4names.names(c["id"])
            for sid, label in d["installed"].items():
                sid = int(sid)
                if sid in known:
                    continue
                n = names.get(sid, {})
                r = console_row(sid, ps3_of(sid), label, n.get("artist", "?"), n.get("title", f"unbekannt ({label})"),
                                {"hinweis": "Demo" if n.get("demo") else ""})
                r["label"] = r["label"] or label
                r["only_on"].append(c["id"])
        elif c["type"] == "ps3":  # MiSTer: folders without a song id, shown in its console box ("nicht aus dieser Bibliothek")
            for psid, m in d["songs"].items():
                psid = int(psid)
                sid = library.songid.ps4_id(psid)
                if psid in seen_ps3 or sid in known:
                    continue
                r = console_row(sid, psid, "", m["artist"], m["title"], {"origin": m["gamever"]})
                r["only_on"].append(c["id"])
    for r in extra.values():
        r["on"] = {cid: "installed" if r["id"] in inst else "no" for cid, inst, _ in ps4s}
        r["on"].update({cid: "yes" if r["ps3_id"] in dirs else "no" for cid, dirs in ps3s})
        r["only_on"] = [cid for cid, st in r["on"].items() if st in ("installed", "yes")] or r["only_on"]
        r["only_console"] = r["only_on"][0]
        out.append(r)
    add_cells(out, cons)
    return out


def add_cells(rows: list[dict], cons: list[tuple[dict, dict]]):
    """row["cells"] = {console id: {want, k, have, can, keep, why}}: the tick "should be on this console" and the
    state it gives (manager/sync.py), for every enabled console. A console not read yet counts as empty: songs can
    be ticked for it before its first read (sync.ensure then adds what is on it)."""
    read = [c["id"] for c, _ in cons]
    active = consoles.active(cfg)
    types = {c["id"]: c["type"] for c in active}
    sync.ensure(rows, read)
    sel = sync.load()["want"]
    want = {cid: set(sel.get(cid, [])) for cid in types}
    repl = store.load("ps4_replace", {})
    ps3_written = store.load("ps3_written", {})
    ps3_dir = Path(ps3versions.settings()["dir"])  # kept PS3 versions: built after the last transfer -> outdated
    ss = songs()
    auto_new(rows, want)
    fps = {cid: engine.fingerprints(cid) for cid in types if types[cid] == "ps3"}
    sizes = {cid: (consoles.load(cid) or {}).get("sizes") or {} for cid in types if types[cid] == "ps4"}
    misters = {c["id"]: (mister.profile(c), store.load(f"mister_{c['id']}", {})) for c in active if c["type"] == "mister"}
    names = {c["id"]: c["name"] for c in active}

    def outdated(cid: str, r: dict) -> str | None:
        """Why the device's copy is old although the version on the PC is current (engine: fingerprints)."""
        s = ss.get(r["id"])
        if not s:
            return None
        if cid in misters:
            return mister.profile_stale(misters[cid][1].get(str(r["id"])), misters[cid][0])
        if types[cid] == "ps4":
            return engine.ps4_outdated(sizes[cid].get(s.get("label") or ""), s, names[cid])
        dev = fps[cid].get(str(r["id"]))
        kept = ps3_dir / str(s.get("ps3_id")) if s.get("ps3_id") else None
        pc = engine.pc_fp_ps3(kept)
        if dev and pc:  # sent with a fingerprint: that decides
            return engine.outdated(dev, pc, f"der {names[cid]}")
        return sync.ps3_outdated(s, ps3_written, ps3_dir)  # sent before fingerprints, or never by StarDex
    for r in rows:
        cells = {}
        for cid in types:
            on = (r.get("on") or {}).get(cid)
            if on is None and cid not in read and not r.get("only_console") and (types[cid] != "ps3" or r.get("ps3_id")):
                on = "no"  # unread console: nothing known on it yet
            if on is None:
                continue
            if r.get("new"):
                c = {"have": "", "can": False, "keep": "na",
                     "why": "noch nicht umgewandelt – bekommt erst beim Bau des PS4-Pakets eine Song-ID"}
            else:
                c = sync.cell(on, (r.get("fmt") or {}).get(types[cid]), r["id"] in repl.get(cid, []),
                              outdated(cid, r))
            c["want"] = r["id"] in want[cid]
            c["k"] = sync.state(c, c["want"])
            c["s"] = engine.state(c, c["want"])
            if on in sync.WAIT and c["s"] == "todo":
                c["why"] = c.get("why") or engine.WAIT_TODO.get(on, "")
            cells[cid] = c
        r["cells"] = cells


def auto_new(rows: list[dict], want: dict[str, set]):
    """Rule "Neue Songs automatisch auf" (settings auto_new: [console ids]): a song id never seen before gets ticked
    for these devices. The first run only remembers the ids there are (nothing existing changes)."""
    known = store.load("known_ids", None)
    ids = [r["id"] for r in rows if r["id"] > 0 and not r.get("only_console")]
    if known is None:
        store.save("known_ids", ids)
        return
    seen = set(known)
    new = [i for i in ids if i not in seen]
    if not new:
        return
    targets = [c for c in store.load("settings", {}).get("auto_new", []) if c in want]
    for cid in targets:
        sync.set_want(cid, new, True)
        want[cid] |= set(new)
    store.save("known_ids", known + new)
    if targets:
        store.log("sync", f"{len(new)} neue Songs automatisch ausgewählt für " + ", ".join(consoles.name(cfg, c) for c in targets))


@app.get("/")
def index():
    r = send_file(Path(__file__).parent / "index.html", max_age=0)
    r.headers["Cache-Control"] = "no-store"  # always the current UI after updates
    return r


@app.get("/i18n.js")
def i18n_js():
    r = send_file(Path(__file__).parent / "i18n.js", max_age=0)
    r.headers["Cache-Control"] = "no-store"
    return r


def profile_text(c: dict) -> str:
    """How the versions for this console are built (settings → Fassungen), one line for the device card."""
    v = versions.get()[c["type"]]
    loud = "Lautheit unverändert" if v["loudness"] is None else f"{v['loudness']:g} LUFS".replace("-", "−")
    adrs = {"full": "Stimmreduzierung an", "nodemucs": "Stimmreduzierung nur PS2", "off": "Stimmreduzierung aus"}[
        store.load("settings", {}).get("adrs", "full")]
    if c["type"] == "ps4":
        video = "bis 1080p" if v["video"] == "1080" else "720p"
        disc = " · Disc-Pack verkleinert" if c.get("install") == "disc" and v.get("disc_crf") else ""
        return f"{loud} · {video} · {adrs}{disc}"
    if c["type"] == "ps3":
        return f"{loud} · höchstens 720p · {adrs}"
    p = mister.profile(c)
    return f"{loud} · 640×360 MPEG-1 bis {p.peak} kbit/s"


def consoles_info() -> list[dict]:
    """All configured consoles with their last scan (for the header, the consoles tab and the settings)."""
    out = []
    ask = sync.load()["ask"]
    for c in consoles.all_consoles(cfg):
        cid, d = c["id"], consoles.load(c["id"])
        x = {"id": cid, "type": c["type"], "name": c["name"], "host": c["host"], "port": c["port"],
             "enabled": c.get("enabled", True), "online": consoles.online.get(cid, False),
             "user_time": userdata.load(cid)["time"], "time": None,
             "queued": len(store.load("deploy_pending", {}).get(cid, [])),
             "ask": ask.get(cid, True), "profile": profile_text(c)}
        if c["type"] == "mister":
            x.update(user=c.get("user", "root"), root=mister.root(c), pass_set=bool(mister.password(cid)),
                     video_profile=mister.profile(c).key, video_peak=c.get("video_peak"))
        if c["type"] == "ps4":
            x["install"] = c.get("install", "pkg")
            x["replace"] = len(store.load("ps4_replace", {}).get(cid, []))
            if x["install"] == "disc":
                st = discpack.state(cid)
                x["disc"] = {"songs": len(st["songs"]), "uploaded": len(st["uploaded"]), "time": st["time"],
                             "size": st["size"], "pending": discpack.pending(cid), "crf": discpack.crf()}
        if d:
            x.update(time=d["time"], free=d.get("free"))
            if c["type"] == "mister":
                known = {mister.folder_name(s) for s in songs().values() if mister.source(s)}
                x["songs"], x["ssh"] = len(d["folders"]), d.get("ssh")
                x["foreign"] = len([n for n in d["folders"] if n not in known])  # not from this library
                errs = store.load(f"mister_{cid}", {})
                x["failed"] = len([1 for v in errs.values() if v.get("error")])
            elif c["type"] == "ps4":
                inst = {int(k) for k in d["installed"]}
                x["installed"], x["pending"] = len(inst), len(d["pending"])
                lab = [(n, re.search(r"-([0-9A-Z]{16})\.pkg$", n)) for n in d["pending"]]
                x["cleanup"] = [n for n, m in lab if m and library.songid.id_from_label(m.group(1)) in inst]
                x["nodialog"] = d.get("nodialog")
            else:
                x["songs"] = len(d["dirs"])
                by3 = {s["ps3_id"]: s["id"] for s in songs().values() if s.get("ps3_id") and ps3write.ps3_source(s)}
                x["unlisted"] = [by3[i] for i in d.get("unlisted", []) if i in by3]  # library ids, ready to enter
                x["duetfix"] = len(ps3write.duet_fix_candidates(cfg, cid))
        out.append(x)
    return out


@app.get("/api/library")
def api_library():
    return jsonify({"songs": merged(), "built": state["built"], "consoles": consoles_info(), "count": len(songs()),
                    "library_root": cfg.get("library_root")})


@app.get("/api/status")
def api_status():
    """Cheap poll for the UI: console online flags and cache times."""
    times = {}
    for c in consoles.all_consoles(cfg):
        d = consoles.load(c["id"])
        times[c["id"]] = d and d["time"]
    return jsonify({"online": consoles.online, "times": times, "built": state["built"], "checked": consoles.checked,
                    "user": state.get("user_time")})


@app.post("/api/rescan/pc")
def api_rescan_pc():
    if request.args.get("editions"):
        editions.build()
    reload_pc()
    return jsonify(ok=True)


@app.post("/api/scan/<console>")
def api_scan(console):
    if console not in console_ids():
        abort(404)
    try:
        consoles.scan(cfg, console)
        consoles.online[console] = True
        return jsonify(ok=True)
    except Exception as e:  # noqa: BLE001
        consoles.online[console] = False
        return jsonify(ok=False, error=f"{type(e).__name__}: {e}"), 502


@app.get("/api/song/<int(signed=True):sid>")
def api_song(sid):
    s = song_or_404(sid)
    d = {k: v for k, v in s.items() if k != "key"}
    d["issues"] = open_issues(s, decisions()["dupes"])
    us = s["sources"].get("ultrastar", {})
    d["can_edit"] = bool(us.get("txt"))
    d["media"] = [k for k in ("us", "usvideo", "ps3disc", "ps3", "ps3ver") if media_path(s, k)]
    if s.get("pkg") and Path(s["pkg"]["file"]).exists():
        d["media"].append("pkg")  # unpacked only when played
    d["charts"] = userdata.charts(sid, console_ids())
    d["usable"] = sources.usable(s)
    if s.get("usdb"):
        d["usdb"] = {**s["usdb"], "own_video": usdbdl.own_videos().get(str(s["usdb"].get("id")))}
    return jsonify(d)


@app.post("/api/usdb/video")
def api_usdb_video():
    """Own video for a USDB song: {"usdb": id, "url": YouTube link/id or "" (back to USDB's link)}. Only saved –
    the page then loads the song again (/api/usdb/download with force)."""
    b = request.get_json(force=True)
    if not str(b.get("usdb", "")).isdigit():
        return jsonify(ok=False, error="USDB-ID fehlt"), 400
    raw = (b.get("url") or "").strip()
    url = usdbdl.clean_video_url(raw) if raw else None
    if raw and not url:
        return jsonify(ok=False, error="Keine gültige Adresse – YouTube-Link (oder Video-ID) eintragen"), 400
    usdbdl.set_own_video(int(b["usdb"]), url)
    store.log("usdb", f"USDB {b['usdb']}: " + (f"eigenes Video {url}" if url else "wieder das Video von USDB"))
    return jsonify(ok=True, url=url)


def cover_version(s: dict) -> str:
    """Part of the cover's URL that changes with the picture: new UltraStar songs share temporary ids (-1, -2 …) that
    move to another song once one is built, and a USDB update brings a new cover under the same id – without it the
    browser kept showing the old picture for a day (Arcade Fire showed the cover of "Troy", 21.12.)."""
    us = s["sources"].get("ultrastar", {}).get("cover")
    if not us:
        return str(s["id"])
    sig = (sources.signature(s, "ultrastar") or {}).get(Path(us).name) or []  # cached per library build
    return hashlib.sha1(f"{us}|{sig}".encode("utf-8")).hexdigest()[:10]


@app.get("/api/cover/<int(signed=True):sid>")
def api_cover(sid):
    c = covers.cover(song_or_404(sid))
    # temporary ids (new songs) belong to another song tomorrow: never keep those
    return send_file(c, max_age=86400 if sid > 0 else 0) if c else abort(404)


def media_path(s: dict, kind: str) -> Path | None:
    """us = UltraStar audio (timing master), usvideo = UltraStar video, ps3 = PS3 library video."""
    if kind in ("us", "usvideo"):
        us = s["sources"].get("ultrastar", {})
        folder = Path(us.get("folder", ""))
        if not us.get("txt"):
            return None
        if kind == "usvideo":
            v = us.get("video")
            return Path(v) if v and Path(v).exists() else None
        h = library.us_header(folder)
        a = h.get("MP3") or h.get("AUDIO")
        return folder / a if a and (folder / a).exists() else None
    d = media_dir(s, kind)
    for n in ("video.mp4", "preview.mp4"):
        if d and (d / n).exists():
            return d / n
    return None


PKG_MEDIA = Path(__file__).parent / "cache" / "pkgmedia"
_pkg_lock = threading.Lock()


def media_dir(s: dict, kind: str, extract: bool = True) -> Path | None:
    """Folder with video.mp4 + melody*.xml: ps3 = PS3 library, ps3disc = imported disc, ps3ver = stored PS3 version
    (made for the PS3, e.g. PS2 songs), pkg = our PS4 package (unpacked on first use into cache/pkgmedia, last 5 kept)."""
    if kind in ("ps3", "ps3disc"):
        d = s["sources"].get("ps3lib" if kind == "ps3" else "ps3disc", {}).get("dir")
        return Path(d) if d else None
    if kind == "ps3ver":
        d = ps3versions.stored(ps3_of(s["id"])) if s["id"] > 0 else None
        return d if d and (d / "video.mp4").exists() else None
    if kind == "pkg" and s.get("pkg") and Path(s["pkg"]["file"]).exists():
        pkg, out = Path(s["pkg"]["file"]), PKG_MEDIA / str(s["id"])
        if (out / "video.mp4").exists() and (out / "video.mp4").stat().st_mtime >= pkg.stat().st_mtime:
            return out
        if not extract:
            return out
        with _pkg_lock:
            if not ((out / "video.mp4").exists() and (out / "video.mp4").stat().st_mtime >= pkg.stat().st_mtime):
                import subprocess
                tmp = PKG_MEDIA / f"_x{s['id']}"
                shutil.rmtree(tmp, ignore_errors=True)
                subprocess.run(["dotnet", str(library.ROOT / "tools" / "PkgTool" / "PkgTool.Core.dll"), "pkg_extract",
                                str(pkg), str(tmp)], capture_output=True, check=True)
                src = next(tmp.glob(f"uroot/Prod_Sku_*/{s['id']}"))
                shutil.rmtree(out, ignore_errors=True)
                out.mkdir(parents=True)
                for f in list(src.glob("melody*.xml")) + [src / "video.mp4"]:
                    shutil.move(str(f), out / f.name)
                shutil.rmtree(tmp, ignore_errors=True)
                for old in sorted((x for x in PKG_MEDIA.iterdir() if x.is_dir() and not x.name.startswith("_")),
                                  key=lambda x: x.stat().st_mtime)[:-5]:
                    shutil.rmtree(old, ignore_errors=True)
        return out
    return None


mister.extract_pkg = lambda s: media_dir(s, "pkg")  # SingStar songs only in our PS4 package (PS2 discs)


@app.get("/api/media/<int(signed=True):sid>/<kind>")
def api_media(sid, kind):
    p = media_path(song_or_404(sid), kind)
    return send_file(p, conditional=True) if p else abort(404)


@app.get("/api/lyrics/<int(signed=True):sid>/<kind>")
def api_lyrics(sid, kind):
    s = song_or_404(sid)
    if kind == "us" and s["sources"].get("ultrastar", {}).get("txt"):
        return jsonify(lyrics.ultrastar(Path(s["sources"]["ultrastar"]["txt"])))
    d = media_dir(s, kind)
    if d:
        mel = sorted(Path(d).glob("melody*.xml"), key=lambda p: len(p.name))
        if mel:
            return jsonify(lyrics.melody(mel[-1]))
    abort(404)


EDITABLE = {"artist": "ARTIST", "title": "TITLE", "year": "YEAR", "genre": "GENRE", "language": "LANGUAGE",
            "gap": "GAP", "videogap": "VIDEOGAP"}


@app.post("/api/song/<int(signed=True):sid>/edit")
def api_edit(sid):
    s = song_or_404(sid)
    us = s["sources"].get("ultrastar", {})
    if not us.get("txt"):
        return jsonify(ok=False, error="Nur UltraStar-Songs sind bearbeitbar"), 400
    txt = Path(us["txt"])
    body = request.get_json(force=True)
    raw = txt.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text, enc = raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        text, enc = raw.decode("cp1252"), "cp1252"
    old_head = library.us_header(txt.parent)
    lines = text.splitlines(keepends=True)
    changed = []
    for key, tag in EDITABLE.items():
        if key not in body or body[key] is None:
            continue
        val = str(body[key]).strip()
        if val == old_head.get(tag, ""):
            continue
        idx = next((i for i, ln in enumerate(lines) if ln.upper().startswith(f"#{tag}:")), None)
        nl = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
        if idx is not None:
            if val:
                lines[idx] = f"#{tag}:{val}{nl}"
            else:
                del lines[idx]
        elif val:
            last = max((i for i, ln in enumerate(lines) if ln.startswith("#")), default=-1)
            lines.insert(last + 1, f"#{tag}:{val}{nl}")
        changed.append(f"{tag}: {old_head.get(tag, '')!r} → {val!r}")
    if not changed:
        return jsonify(ok=True, changed=[])
    bdir = store.backups() / "ultrastar"
    bdir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(txt, bdir / f"{txt.stem}_{time.strftime('%Y%m%d-%H%M%S')}.txt")
    txt.write_bytes((b"\xef\xbb\xbf" if bom else b"") + "".join(lines).encode(enc, errors="replace"))
    # keep the song id when artist/title change (song_ids.json is keyed by "#ARTIST - #TITLE")
    new_head = library.us_header(txt.parent)
    old_key = f"{old_head.get('ARTIST', '')} - {old_head.get('TITLE', '')}"
    new_key = f"{new_head.get('ARTIST', '')} - {new_head.get('TITLE', '')}"
    if old_key != new_key and sid > 0:
        reg_p = library.path(cfg["song_ids"])
        reg = library.song_ids(cfg)
        reg.pop(old_key, None)
        reg[new_key] = sid
        reg_p.write_text(json.dumps(dict(sorted(reg.items())), ensure_ascii=False, indent=1), "utf-8")
    store.log("edit", f"{new_key}: " + "; ".join(changed))
    reload_pc()
    return jsonify(ok=True, changed=changed)


def best_source(s: dict, want: str | None = None) -> str | None:
    """Source a PS4 package is built from: want if usable, else the song's master (manager/sources.py)."""
    return sources.ps4_build(s, want)


def start_build(items: list, title: str | None = None, targets: list[str] | None = None,
                rollout_to: list[str] | None = None) -> consoles.BuildJob:
    """targets: console ids the new songs go to once their packages are built (see deploy).
    rollout_to: console ids where the songs are already and get replaced by the new version (see rollout)."""
    job = consoles.BuildJob(cfg, items, title)

    def after():
        reload_pc()
        if targets:
            job.nexts = deploy([s["id"] for s, _ in items], targets, job.title)
        if rollout_to:
            job.nexts = rollout([s["id"] for s, _ in items], rollout_to, job.title)
        if getattr(job, "nexts", None):
            job.next = job.nexts[0]
    job.after = after
    return job.start()


def rollout(ids: list[int], cids: list[str], why: str = "") -> list[int]:
    """Songs that changed (new USDB version, rebuilt): nothing to note any more – the devices that have them see the
    newer version on the PC (engine.py) and their runners replace them."""
    for cid in cids:
        if cid in console_ids():
            engine.Runner.get(EngineCtx, cid).kick()
    return []


def resolve_ids(ids: list[int]) -> list[int]:
    """New UltraStar songs carry a temporary negative id until their first build; after it they have their own."""
    if all(i > 0 for i in ids):
        return ids
    old = {s["id"]: s for s in (state["songs"] or {}).values()}
    reg = library.song_ids(cfg)
    out = []
    for i in ids:
        if i > 0:
            out.append(i)
        elif (name := ((old.get(i) or {}).get("sources", {}).get("ultrastar") or {}).get("name")) and reg.get(name):
            out.append(reg[name])
    return out


def deploy(ids: list[int], cids: list[str], why: str = "") -> list[int]:
    """Bring songs onto the chosen devices (disc import, USDB, "Jetzt auf …"): tick them; the runners do the rest."""
    ids = [i for i in resolve_ids(ids) if i > 0]
    for cid in cids:
        if cid not in console_ids() or not ids:
            continue
        sync.set_want(cid, ids, True)
        store.log("deploy", f"{consoles.name(cfg, cid)}: {len(ids)} Songs ausgewählt ({why})", console=cid)
        engine.Runner.get(EngineCtx, cid).kick()
    return []


def deploy_busy(cid: str) -> bool:
    return any(not j.finished and (getattr(j, "cid", None) == cid or cid in getattr(j, "cids", []))
               for j in consoles.Job.all.values())


def migrate_pending():
    """Songs noted for a device by the old way (deploy_pending.json) become ticks, once."""
    pend = store.load("deploy_pending", {})
    for cid, ids in pend.items():
        if cid in console_ids() and ids:
            sync.set_want(cid, ids, True)
    if pend:
        store.save("deploy_pending", {})


@app.post("/api/sync/want")
def api_sync_want():
    """Tick or untick songs for one console: {"console", "ids": [...], "on": bool}. Changes only the selection."""
    b = request.get_json(force=True)
    cid = b.get("console")
    if cid not in console_ids():
        abort(404)
    ids = [int(i) for i in b.get("ids", []) if isinstance(i, int) or str(i).isdigit()]
    n = sync.set_want(cid, [i for i in ids if i > 0], bool(b.get("on")))
    engine.Runner.get(EngineCtx, cid).kick()  # a tick is an order: the device's runner takes it up
    return jsonify(ok=True, count=n)


@app.post("/api/sync/ask")
def api_sync_ask():
    """Ask whether to sync when the console comes online: {"console", "on": bool}."""
    b = request.get_json(force=True)
    if b.get("console") not in console_ids():
        abort(404)
    sync.set_ask(b["console"], bool(b.get("on")))
    return jsonify(ok=True)


# ---------------------------------------------------------------- Abgleich-Motor (manager/engine.py)
def _sel(rows: list[dict], cid: str, st: str, ss: dict | None = None) -> list[dict]:
    return [r for r in rows if (r.get("cells") or {}).get(cid, {}).get("s") == st and (ss is None or r["id"] in ss)]


def _job_errors(errs: list[str], what: str):
    if errs:
        raise RuntimeError(f"{what}: {errs[0]}" + (f" (+{len(errs) - 1} weitere)" if len(errs) > 1 else ""))


def engine_run(cid: str, rows: list[dict], runner: engine.Runner) -> dict | None:
    """One round for one device: do the next thing that can be done; None = something was done (look again),
    else the waiting state {"kind", "text"[, "action"]} for the queue."""
    c, ss = consoles.get(cfg, cid), songs()
    todo, upd, rem = _sel(rows, cid, "todo", ss), _sel(rows, cid, "update", ss), _sel(rows, cid, "remove")
    on = lambda r: (r.get("on") or {}).get(cid)  # noqa: E731
    if c["type"] == "ps4":
        return _run_ps4(c, ss, todo, upd, rem, on, runner)
    if c["type"] == "ps3":
        items = [ss[r["id"]] for r in todo + upd if ps3write.ps3_source(ss[r["id"]])]
        gone = [{"ps3_id": r["ps3_id"], "artist": r["artist"], "title": r["title"]} for r in rem if r.get("ps3_id")]
        if gone:
            runner.guard("remove", [g["ps3_id"] for g in gone])
            _job_errors(runner.wait_job(ps3write.PS3RemoveJob(cfg, cid, gone)), "Entfernen")
        if items:
            items = items[:engine_batch(c)]
            runner.guard("write", [s["id"] for s in items])
            _job_errors(runner.wait_job(ps3write.PS3WriteJob(cfg, items, [cid])), "Übertragen")
        reload_pc()
        if not (gone or items):
            return {"kind": "stuck", "text": "nichts davon lässt sich übertragen – Gründe beim Song"}
        return None
    items = [ss[r["id"]] for r in todo + upd if mister.source(ss[r["id"]])]  # MiSTer
    gone = [ss[r["id"]] for r in rem if r["id"] in ss and mister.source(ss[r["id"]])]
    if gone:
        runner.guard("remove", [s["id"] for s in gone])
        _job_errors(runner.wait_job(mister.RemoveJob(cfg, cid, gone, restart=not items)), "Entfernen")
    if items:
        runner.guard("write", [s["id"] for s in items])
        job = mister.ExportJob(cfg, cid, items)
        job.library = ss
        _job_errors(runner.wait_job(job), "Übertragen")
    reload_pc()
    if not (gone or items):
        return {"kind": "stuck", "text": "nichts davon lässt sich übertragen – Gründe beim Song"}
    return None


def engine_batch(c: dict) -> int:
    """Songs per PS3 round: the song lists are written once per round, so a long transfer shows progress and an
    interruption loses little."""
    return 40


def _run_ps4(c, ss, todo, upd, rem, on, runner) -> dict | None:
    cid = c["id"]
    if c.get("install") == "disc":  # disc pack: the pack is rebuilt and sent by its own job (auto_discpack)
        st = discpack.state(cid)
        gone = {r["id"] for r in rem}
        want = [r["id"] for r in todo + upd]
        new =[i for i in st["songs"] if i not in gone] + [i for i in want if i not in st["songs"]]
        if new != st["songs"]:
            st["songs"] = new
            discpack.save_state(cid, st)
        return {"kind": "disc", "text": "das Disc-Pack wird übertragen, sobald SingStar läuft – danach SingStar neu starten"}
    # 1. build what has no package or an outdated one
    build = [(ss[r["id"]], src) for r in todo + upd
             if (not ss[r["id"]]["pkg"] or (r.get("fmt") or {}).get("ps4", {}).get("state") in ("stale", "other"))
             and (src := best_source(ss[r["id"]]))]
    if build:
        runner.guard("build", [s["id"] for s, _ in build])
        _job_errors(runner.wait_job(consoles.BuildJob(cfg, build, f"{c['name']}: {len(build)} Pakete bauen")),
                    "Pakete bauen")
        reload_pc()
        return None
    # 2. new songs: package to /data/pkg (the PS4 installs it with the GoldHEN package installer)
    up = [ss[r["id"]]["pkg"]["file"] for r in todo if on(r) not in ("pending", "installed") and ss[r["id"]]["pkg"]]
    if up:
        runner.guard("upload", up)
        _job_errors(runner.wait_job(consoles.UploadJob(cfg, up, cid)), "Hochladen")
        consoles.scan(cfg, cid)
        return None
    # 3. unticked packages still waiting in /data/pkg: delete
    pend = [r["pkg"]["name"] for r in rem if on(r) == "pending" and r.get("pkg")]
    if pend:
        consoles.delete_pending(cfg, pend, cid)
        consoles.scan(cfg, cid)
        return None
    # 4. installed packages with a newer version on the PC: overwrite ac.pkg, only with SingStar closed
    repl = [ss[r["id"]] for r in upd if on(r) == "installed" and ss[r["id"]]["pkg"]]
    if repl:
        running = engine.ps4_running(c["host"])
        if running == engine.TITLE or (running is False and not runner.started):
            return {"kind": "singstar", "text": f"{len(repl)} Songs warten aufs Ersetzen – dafür muss SingStar beendet sein",
                    "action": "close_singstar" if engine.can_close_singstar() else "start"}
        runner.guard("replace", [s["id"] for s in repl])
        job = consoles.ReplaceAllJob(cfg, repl, cid)

        def done(sid, cid=cid):
            rp = store.load("ps4_replace", {})
            if sid in rp.get(cid, []):
                rp[cid] = [i for i in rp[cid] if i != sid]
                store.save("ps4_replace", {k: v for k, v in rp.items() if v})
        job.on_done = done
        _job_errors(runner.wait_job(job), "Ersetzen")
        consoles.scan(cfg, cid)
        reload_pc()
        return None
    # 5. what only the user can do
    waiting = [r for r in todo if on(r) == "pending"]
    inst = [r for r in rem if on(r) == "installed"]
    parts = []
    if waiting:
        parts.append(f"{len(waiting)} neue Pakete liegen bereit – auf der PS4 im GoldHEN-Paket-Installer installieren")
    if inst:
        parts.append(f"{len(inst)} Songs lassen sich nur in SingStar löschen (Einstellungen → Songs löschen): "
                     + ", ".join(r["title"] for r in inst[:5]) + (" …" if len(inst) > 5 else ""))
    if parts:
        return {"kind": "user", "text": " · ".join(parts)}
    return {"kind": "stuck", "text": "nichts davon lässt sich übertragen – Gründe beim Song"}


class EngineCtx:
    """What engine.Runner needs from the app."""
    @staticmethod
    def rows(cid):
        return merged()

    @staticmethod
    def run(cid, rows, runner):
        return engine_run(cid, rows, runner)

    @staticmethod
    def online(cid):
        return bool(consoles.online.get(cid))

    @staticmethod
    def busy(cid):
        return deploy_busy(cid)

    @staticmethod
    def name(cid):
        return consoles.name(cfg, cid)

    @staticmethod
    def mode(cid):
        try:
            return engine.settings_mode(consoles.get(cfg, cid))
        except KeyError:
            return "auto"


def runners() -> list[engine.Runner]:
    return [engine.Runner.get(EngineCtx, c["id"]) for c in consoles.active(cfg)]


@app.get("/api/queue")
def api_queue():
    """Per device: the runner's state, counts per state and the first songs of each list (docs/ABGLEICH.md)."""
    rows = merged()
    out = []
    for r in runners():
        c = consoles.get(cfg, r.cid)
        lists = {st: [{"id": x["id"], "artist": x["artist"], "title": x["title"],
                       "why": x["cells"][r.cid].get("why", "") if st != "remove" else ""}
                      for x in _sel(rows, r.cid, st)][:200]
                 for st in ("todo", "update", "remove", "cannot")}
        out.append({**r.state(), "name": c["name"], "type": c["type"], "online": bool(consoles.online.get(r.cid)),
                    "counts": engine.counts(rows, r.cid), "lists": lists,
                    "can_close_singstar": c["type"] == "ps4" and engine.can_close_singstar()})
    return jsonify(devices=out, auto_new=store.load("settings", {}).get("auto_new", []))


@app.post("/api/queue/<cid>/<action>")
def api_queue_action(cid, action):
    """start (manual device / confirm SingStar closed), pause, resume, retry, close_singstar."""
    if cid not in console_ids():
        abort(404)
    r = engine.Runner.get(EngineCtx, cid)
    if action == "start":
        r.started, r.paused, r.retry_at = True, False, 0
    elif action == "pause":
        r.paused = True
    elif action in ("resume", "retry"):
        r.paused, r.retry_at = False, 0
    elif action == "close_singstar":
        ok, text = engine.close_singstar()
        if not ok:
            return jsonify(ok=False, error=text), 400
        store.log("engine", f"{consoles.name(cfg, cid)}: SingStar beendet (Fernsteuerung)", console=cid)
        time.sleep(3)
    else:
        abort(404)
    r.kick()
    return jsonify(ok=True, state=r.state())


@app.post("/api/queue/auto_new")
def api_queue_auto_new():
    """Rule "Neue Songs automatisch auf": {"consoles": [ids]}."""
    ids = [c for c in request.get_json(force=True).get("consoles", []) if c in console_ids()]
    st = store.load("settings", {})
    st["auto_new"] = ids
    store.save("settings", st)
    return jsonify(ok=True, auto_new=ids)


@app.post("/api/sync/run")
def api_sync_run():
    """Kept for old pages: {"consoles": [...]} – starts those devices' runners now (manual devices included).
    "ids" (only these songs): ticks them first."""
    b = request.get_json(force=True)
    active = [c["id"] for c in consoles.active(cfg)]
    cids = [c for c in (b.get("consoles") or active) if c in active]
    ids = [int(i) for i in b.get("ids") or [] if str(i).isdigit()]
    for cid in cids:
        if ids:
            sync.set_want(cid, ids, True)
        r = engine.Runner.get(EngineCtx, cid)
        r.started, r.paused, r.retry_at = True, False, 0
        r.kick()
    return jsonify(ok=True, jobs=[], notes=[])


@app.post("/api/song/<int(signed=True):sid>/source")
def api_song_source(sid):
    """Choose the song's master source ({"source": key}, null = automatic). Every target uses it if it can."""
    s = song_or_404(sid)
    src = request.get_json(force=True).get("source")
    if src and src not in sources.usable(s):
        return jsonify(ok=False, error="Diese Quelle ist für den Song nicht verwendbar"), 400
    sources.set_choice(sid, src)
    store.log("source", f"{s['artist']} – {s['title']}: Master-Quelle "
                        + (sources.LABEL[src] if src else "automatisch"))
    reload_pc()
    return jsonify(ok=True)


@app.post("/api/song/<int(signed=True):sid>/rebuild")
def api_rebuild(sid):
    s = song_or_404(sid)
    src = best_source(s, request.get_json(force=True).get("source"))
    if not src:
        return jsonify(ok=False, error="Keine verwendbare Quelle für diesen Song"), 400
    return jsonify(ok=True, job=start_build([(s, src)]).id)


@app.post("/api/build")
def api_build():
    """Build PS4 packages for many songs: {"ids": [...], "missing_only": true}."""
    b = request.get_json(force=True)
    ss = songs()
    items, skipped = [], []
    for i in b.get("ids", []):
        s = ss.get(i)
        if not s:
            continue
        if b.get("missing_only", True) and s["pkg"]:
            continue
        src = best_source(s)
        (items.append((s, src)) if src else skipped.append(i))
    if not items:
        return jsonify(ok=False, error="Nichts zu bauen" + (f" ({len(skipped)} ohne verwendbare Quelle)" if skipped else "")), 400
    return jsonify(ok=True, job=start_build(items).id, count=len(items), skipped=skipped)


IMPORT_EXT = (".iso", ".7z", ".zip", ".rar")


@app.get("/api/import/list")
def api_import_list():
    d = Path(request.args.get("dir", "")).expanduser()
    if not d.is_dir():
        return jsonify(ok=False, error="Ordner nicht gefunden"), 400
    ps3_root, ps2_root = library.path(cfg["ps3_imports"]), library.path(cfg["ps2_root"])
    ps3_done = {p.name.lower() for p in ps3_root.glob("*")} if ps3_root.is_dir() else set()
    ps2_done = {p.name.lower() for p in ps2_root.glob("*") if p.is_dir() and any(p.glob("*_ISO"))}
    import disc_import
    files = []
    for f in sorted(list(d.glob("*")) + list(d.glob("*/*"))):
        if f.is_file() and f.suffix.lower() in IMPORT_EXT and "singstar" in f.name.lower()                 and f.stat().st_size > 2**29:
            name = disc_import.disc_name(f)
            in_ps2 = ps2_root in f.parents  # PS2 archives live in the PS2 folder, PS3 elsewhere
            files.append({"path": str(f), "name": name, "gb": round(f.stat().st_size / 2**30, 1),
                          "imported": name.lower() in (ps2_done if in_ps2 else ps3_done)})
    return jsonify(ok=True, files=files)


@app.post("/api/import")
def api_import():
    b = request.get_json(force=True)
    paths = [p for p in b.get("paths", []) if Path(p).is_file()]
    if not paths:
        return jsonify(ok=False, error="Keine Datei gewählt"), 400
    job = consoles.ImportJob(cfg, paths)
    targets = [c for c in b.get("targets", []) if c in console_ids()]

    def after(j):
        reload_pc()
        names = {r["name"] for r in j.results}
        items = []
        for s in songs().values():
            src = best_source(s)
            d = s["sources"].get(src or "", {})
            if src in ("ps3disc", "ps2") and (d.get("disc") in names or any(n in str(d.get("export", "")) for n in names)
                                              or any(n in d.get("disc", "") for n in names)):
                items.append((s, src))
        todo = [(s, src) for s, src in items if not s["pkg"]]
        if b.get("build") and todo:
            nxt = start_build(todo, f"{len(todo)} neue Songs von der Disc bauen", targets)
            j.log.append(f"Paketbau gestartet: {len(todo)} Songs")
            j.next = nxt.id
            ready = [s["id"] for s, _ in items if s["pkg"]]  # already built earlier: transfer right away
        else:
            ready = [s["id"] for s, _ in items]
        if targets and ready:
            j.nexts = deploy(ready, targets, f"Disc-Import {', '.join(sorted(names))}")
            j.next = j.next or (j.nexts[0] if j.nexts else None)
    job.after = after
    return jsonify(ok=True, job=job.start().id)


def inbox_known() -> dict:
    """{"#ARTIST - #TITLE": {"id", "folder"}} of the UltraStar songs in the library (what an inbox song replaces)."""
    out = {}
    for s in songs().values():
        u = s["sources"].get("ultrastar")
        if u and u.get("exists"):
            out[u["name"]] = {"id": s["id"], "folder": u["folder"]}
    return out


INBOX_LOCK = threading.Lock()  # one take at a time (two clicks would move the same folder twice)


@app.get("/api/inbox")
def api_inbox():
    """Songs in the UltraStar inbox (<library>/quellen/eingang), checked; ?count=1: only how many folders."""
    if request.args.get("count"):
        box = inbox.inbox_dir(cfg)
        return jsonify(ok=True, count=sum(1 for p in box.iterdir() if (p.is_dir() and not p.name.startswith("_"))
                                          or p.suffix.lower() == ".zip"))
    return jsonify(ok=True, **inbox.scan(cfg, inbox_known()))


@app.post("/api/inbox/open")
def api_inbox_open():
    """Show the inbox folder in the Explorer (only this folder, no path from the request)."""
    box = inbox.inbox_dir(cfg)
    if hasattr(os, "startfile"):
        os.startfile(box)  # noqa: S606 - fixed folder of the library
    return jsonify(ok=True, dir=str(box))


@app.post("/api/inbox/take")
def api_inbox_take():
    """Move inbox songs into the UltraStar folder: {"ids": [inbox ids], "build": bool, "targets": [console ids]}.
    Replaced songs keep their song id; with build their PS4 package is built again."""
    b = request.get_json(force=True)
    ids = [i for i in b.get("ids", []) if isinstance(i, str)]
    if not ids:
        return jsonify(ok=False, error="Keine Songs gewählt"), 400
    with INBOX_LOCK:
        res = inbox.take(cfg, inbox_known(), ids)
    reload_pc()
    done = {r["folder"]: r for r in res if "folder" in r}
    out = {"ok": True, "results": res}
    tg = [c for c in b.get("targets", []) if c in console_ids()]
    if done and (b.get("build") or tg):  # a console target needs the build: new songs get their song id there
        items = [(s, "ultrastar") for s in songs().values()
                 if not done.get(Path(s["sources"].get("ultrastar", {}).get("folder", "")).name, {"duet": True})["duet"]]
        if items:
            out["job"] = start_build(items, f"{len(items)} Songs aus dem Eingang als PS4-Paket bauen", tg).id
    return jsonify(out)


def targets(b: dict, kind: str) -> list[str]:
    """Console ids of the requested type from the request body ("consoles"); default: all enabled of that type."""
    ok = [c["id"] for c in consoles.active(cfg, kind)]
    want = b.get("consoles")
    return [c for c in want if c in ok] if want else ok


@app.post("/api/song/<int(signed=True):sid>/replace_ps4")
def api_replace(sid):
    s = song_or_404(sid)
    jobs = []
    for cid in targets(request.get_json(force=True, silent=True) or {}, "ps4"):
        d = consoles.load(cid)
        if s["pkg"] and d and str(sid) in d["installed"]:
            jobs.append(consoles.ReplaceJob(cfg, s, cid).start().id)
    if not jobs:
        return jsonify(ok=False, error="Song ist laut letztem Stand auf keiner gewählten PS4 installiert"), 400
    return jsonify(ok=True, job=jobs[0], jobs=jobs)


@app.post("/api/ps4/upload")
def api_upload():
    b = request.get_json(force=True)
    ss = songs()
    files = [ss[i]["pkg"]["file"] for i in b.get("ids", []) if i in ss and ss[i]["pkg"]]
    if not files:
        return jsonify(ok=False, error="Keine Pakete ausgewählt"), 400
    cids = [c for c in targets(b, "ps4") if consoles.get(cfg, c).get("install", "pkg") == "pkg"]
    if not cids:
        return jsonify(ok=False, error="Keine PS4 mit Installation über PKG gewählt"), 400
    jobs = [consoles.UploadJob(cfg, files, cid).start().id for cid in cids]
    return jsonify(ok=True, job=jobs[0], jobs=jobs)


def disc_running(cid: str) -> consoles.Job | None:
    return next((j for j in consoles.Job.all.values() if isinstance(j, discpack.DiscPackJob) and j.cid == cid
                 and not j.finished), None)


def start_disc(cid: str) -> int:
    job = disc_running(cid)
    if job:
        return job.id
    job = discpack.DiscPackJob(cfg, cid, songs())
    job.after = reload_pc
    return job.start().id


@app.post("/api/ps4/discpack")
def api_discpack():
    """Disc pack of a PS4 in install mode "disc": {console, add: [ids], remove: [ids], upload: bool}.
    Changes are kept and uploaded now if the PS4 is reachable, otherwise automatically as soon as it is."""
    b = request.get_json(force=True)
    cid = b.get("console")
    if cid not in console_ids() or consoles.get(cfg, cid).get("install") != "disc":
        return jsonify(ok=False, error="Diese PS4 ist nicht auf Installation per Disc-Pack eingestellt"), 400
    st = discpack.state(cid)
    inst = {int(k) for k in (consoles.load(cid) or {}).get("installed", {})}
    ss = songs()
    add = [i for i in b.get("add", []) if i in ss and ss[i]["pkg"] and i not in inst]
    skipped = len(b.get("add", [])) - len(add)
    st["songs"] = [i for i in dict.fromkeys(st["songs"] + add) if i not in set(b.get("remove", []))]
    discpack.save_state(cid, st)
    if not discpack.pending(cid) and not b.get("upload"):
        return jsonify(ok=True, queued=False, skipped=skipped)
    try:
        f = consoles.connect(consoles.get(cfg, cid), timeout=6)
        try:
            running = discpack.reachable(f)
        finally:
            f.close()
    except Exception:  # noqa: BLE001  console off
        running = False
    if not running:
        return jsonify(ok=True, queued=True, skipped=skipped,
                       note="vorgemerkt – wird übertragen, sobald die PS4 erreichbar ist")
    return jsonify(ok=True, job=start_disc(cid), skipped=skipped)


@app.post("/api/ps4/nodialog")
def api_nodialog():
    b = request.get_json(force=True)
    cid = b.get("console")
    if cid not in console_ids():
        abort(404)
    try:
        return jsonify(ok=True, notes=startpatch.set_on(cfg, cid, bool(b.get("on", True))))
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=f"{type(e).__name__}: {e}"), 502


@app.post("/api/ps4/discsetup")
def api_discsetup():
    cid = request.get_json(force=True).get("console")
    if cid not in console_ids():
        abort(404)
    try:
        return jsonify(ok=True, notes=discpack.setup(cfg, cid))
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=f"{type(e).__name__}: {e}"), 502


def auto_discpack(cid: str):
    """After a scan: the disc pack has open changes -> upload them (target on the user partition, SingStar need
    not run)."""
    c = consoles.get(cfg, cid)
    if c["type"] == "ps4" and c.get("install") == "disc" and discpack.pending(cid) and not disc_running(cid):
        store.log("discpack", f"{c['name']}: vorgemerkte Disc-Pack-Änderungen werden übertragen", console=cid)
        start_disc(cid)


consoles.on_scan.append(auto_discpack)
_disc_probe: dict[str, float] = {}


def disc_tick(cid: str):
    """Monitor round, console online: open disc pack changes -> every 30 s look whether the upload target is
    reachable and upload then. Only while something is pending (GoldHEN FTP serves one client at a time)."""
    c = consoles.get(cfg, cid)
    if c["type"] != "ps4" or c.get("install") != "disc" or not discpack.pending(cid) or disc_running(cid) \
            or any(not j.finished for j in consoles.Job.all.values() if getattr(j, "cid", None) == cid):
        return
    if time.time() - _disc_probe.get(cid, 0) < 30:
        return
    _disc_probe[cid] = time.time()
    f = consoles.connect(c, timeout=6)
    try:
        running = discpack.reachable(f)
    finally:
        f.close()
    if running:
        store.log("discpack", f"{c['name']}: vorgemerkte Disc-Pack-Änderungen werden übertragen", console=cid)
        start_disc(cid)


consoles.on_tick.append(disc_tick)


@app.post("/api/ps4/cleanup")
def api_cleanup():
    b = request.get_json(force=True)
    names, cid = b.get("names", []), b.get("console") or "ps4"
    if cid not in console_ids():
        abort(404)
    try:
        done = consoles.delete_pending(cfg, names, cid)
        consoles.scan(cfg, cid)
        return jsonify(ok=True, deleted=done)
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=str(e)), 502


@app.post("/api/ps3/write")
def api_ps3_write():
    """Build PS3 versions where needed and write the songs to the PS3 (lists changed once, with backups)."""
    ids = request.get_json(force=True).get("ids", [])
    ss = songs()
    items = [ss[i] for i in ids if i in ss and ps3write.ps3_source(ss[i])]
    if not items:
        return jsonify(ok=False, error="Keiner der Songs hat eine Quelle für die PS3 (UltraStar, PS3-Disc oder PS2)"), 400
    cids = targets(request.get_json(force=True), "ps3")
    if not cids:
        return jsonify(ok=False, error="Keine PS3 eingerichtet oder gewählt"), 400
    job = ps3write.PS3WriteJob(cfg, items, cids)
    job.after = reload_pc
    return jsonify(ok=True, job=job.start().id, count=len(items), skipped=len(ids) - len(items))


@app.post("/api/ps3/remove")
def api_ps3_remove():
    """Remove songs from one PS3: {"console", "ps3_ids": [...]} (only songs the last "Lesen" found there).
    The PC copies stay; the songs can be transferred again later."""
    b = request.get_json(force=True)
    cid = b.get("console")
    if cid not in console_ids() or consoles.get(cfg, cid)["type"] != "ps3":
        return jsonify(ok=False, error="Keine PS3 gewählt"), 400
    d = consoles.load(cid) or {}
    on = set(d.get("dirs", [])) | {int(k) for k in d.get("songs", {})}
    pids = sorted({int(x) for x in b.get("ps3_ids", []) if str(x).isdigit()} & on)
    if not pids:
        return jsonify(ok=False, error="Keiner dieser Songs ist laut letztem Lesen auf dieser PS3"), 400
    if deploy_busy(cid):
        return jsonify(ok=False, error="Für diese PS3 läuft schon ein Auftrag"), 409
    by3 = {s["ps3_id"]: s for s in songs().values() if s.get("ps3_id")}
    names = d.get("songs", {})
    items = [{"ps3_id": p, "artist": (by3.get(p) or names.get(str(p)) or {}).get("artist", "?"),
              "title": (by3.get(p) or names.get(str(p)) or {}).get("title", str(p))} for p in pids]
    job = ps3write.PS3RemoveJob(cfg, cid, items)
    job.after = reload_pc
    return jsonify(ok=True, job=job.start().id, count=len(items))


@app.post("/api/pull")
def api_pull():
    """Copy console-only songs to the PC: {console id: [ps3 ids (PS3) or labels (PS4)]}."""
    b = request.get_json(force=True)
    jobs = []
    for c in consoles.active(cfg):
        if not b.get(c["id"]):
            continue
        j = (pull.PullPS3Job(cfg, [int(x) for x in b[c["id"]]], c["id"]) if c["type"] == "ps3"
             else pull.PullPS4Job(cfg, [str(x) for x in b[c["id"]]], c["id"]))
        j.after = reload_pc
        jobs.append(j.start().id)
    return jsonify(ok=bool(jobs), jobs=jobs, error=None if jobs else "nichts ausgewählt")


def console_only(cid: str) -> list[int]:
    d = consoles.load(cid) or {}
    ss = songs()
    if consoles.get(cfg, cid)["type"] == "ps4":
        return sorted(int(k) for k in d.get("installed", {}) if int(k) not in ss)
    known3 = {s["ps3_id"] for s in ss.values() if s.get("ps3_id")}
    return sorted(int(x) for x in d.get("dirs", []) if int(x) not in known3)


def report_console_only(console: str):
    """After a scan: log songs that appeared on a console but are not on the PC (once per song)."""
    now = console_only(console)
    seen = store.load("console_only_seen", {})
    new = [i for i in now if str(i) not in seen.get(console, {})]
    if new:
        store.log("console-only", f"{consoles.name(cfg, console)}: {len(new)} Song(s) nur auf der Konsole, "
                                  "nicht am PC – in der Bibliothek „nur auf Konsole“ → "
                                  "„Auf den PC holen“", songs=new[:200], console=console)
    seen[console] = {str(i): True for i in now}
    store.save("console_only_seen", seen)


consoles.on_scan.append(report_console_only)


def fetch_userdata(console: str):
    """After a scan: favourites/statistics/best scores from the console (in the background, PS3 FTP is slow)."""
    def go():
        try:
            c = consoles.get(cfg, console)
            ftp = consoles.RetryFtp(c, timeout=60, tries=4)
            try:
                if userdata.fetch(ftp, console, c["type"]):
                    state["user_time"] = time.time()
            finally:
                ftp.close()
        except Exception as e:  # noqa: BLE001
            store.log("error", f"{consoles.name(cfg, console)}: Favoriten/Statistik nicht lesbar: {e}")
    threading.Thread(target=go, daemon=True).start()


consoles.on_scan.append(fetch_userdata)


@app.post("/api/ps3/duetfix")
def api_ps3_duetfix():
    """Toolbox songs without a Solo 2 part crash SingStar's duet/battle mode: write the split melodies."""
    cid = request.get_json(force=True).get("console")
    if cid not in console_ids() or consoles.get(cfg, cid)["type"] != "ps3":
        abort(404)
    ids = ps3write.duet_fix_candidates(cfg, cid)
    if not ids:
        return jsonify(ok=False, error="Keine betroffenen Songs auf dieser PS3"), 400
    if deploy_busy(cid):
        return jsonify(ok=False, error="Für diese PS3 läuft schon ein Auftrag"), 409
    return jsonify(ok=True, job=ps3write.DuetFixJob(cfg, cid, ids).start().id)


@app.post("/api/ps3/fixer")
def api_fixer():
    cid = request.args.get("console") or "ps3"
    if cid not in console_ids():
        abort(404)
    return jsonify(ok=True, job=consoles.FixerJob(cfg, cid).start().id)


@app.get("/api/jobs")
def api_jobs():
    return jsonify([j.state() for j in sorted(consoles.Job.all.values(), key=lambda j: -j.id)][:20])


@app.get("/api/jobs/<int:jid>")
def api_job(jid):
    return jsonify((consoles.Job.all.get(jid) or abort(404)).state())


@app.post("/api/jobs/<int:jid>/cancel")
def api_job_cancel(jid):
    (consoles.Job.all.get(jid) or abort(404)).cancelled = True
    return jsonify(ok=True)


@app.post("/api/decision")
def api_decision():
    b = request.get_json(force=True)
    s = song_or_404(int(b["id"]))
    d = decisions()
    if b.get("keep") is None:
        d["dupes"].pop(s["dupe_key"], None)
    else:
        d["dupes"][s["dupe_key"]] = b["keep"]
    store.save("decisions", d)
    return jsonify(ok=True)


@app.route("/api/wishlist", methods=["GET", "POST", "DELETE"])
def api_wishlist():
    wl = store.load("wishlist", [])
    if request.method == "POST":
        b = request.get_json(force=True)
        item = {"id": int(time.time() * 1000), "artist": b.get("artist", "").strip(),
                "title": b.get("title", "").strip(), "note": b.get("note", "").strip(), "added": time.time(),
                "usdb": b.get("usdb")}
        if not item["artist"] and not item["title"]:
            return jsonify(ok=False, error="Interpret oder Titel angeben"), 400
        wl.append(item)
        store.save("wishlist", wl)
    elif request.method == "DELETE":
        wl = [w for w in wl if w["id"] != int(request.args["id"])]
        store.save("wishlist", wl)
    keys = {}
    for s in songs().values():
        keys.setdefault(library.norm(s["artist"]) + "|" + library.norm(s["title"]), s["id"])
    for w in wl:
        w["have"] = keys.get(library.norm(w["artist"]) + "|" + library.norm(w["title"]))
    return jsonify(wl)


@app.post("/api/wishlist/<int:wid>")
def api_wish_update(wid):
    wl = store.load("wishlist", [])
    for w in wl:
        if w["id"] == wid:
            w.update({k: v for k, v in request.get_json(force=True).items() if k in ("usdb", "note")})
    store.save("wishlist", wl)
    return jsonify(ok=True)


@app.post("/api/usdb/search")
def api_usdb():
    b = request.get_json(force=True)
    try:
        return jsonify(ok=True, results=usdb.search(b.get("artist", ""), b.get("title", "")))
    except usdb.UsdbError as e:
        return jsonify(ok=False, error=str(e)), 400
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=f"USDB nicht erreichbar: {e}"), 502


USDB_BUSY: dict[int, consoles.Job] = {}  # usdb id -> download job; busy until it and its package build are done
USDB_BUSY_LOCK = threading.Lock()


def _usdb_busy(job: consoles.Job) -> bool:
    if not job.finished:
        return True
    nxt = consoles.Job.all.get(getattr(job, "next", None))
    return bool(nxt and not nxt.finished)


@app.post("/api/usdb/download")
def api_usdb_download():
    """Load songs from USDB into the UltraStar folder: {"ids": [usdb ids], "build": bool, "video": bool}."""
    b = request.get_json(force=True)
    ids = list(dict.fromkeys(int(i) for i in b.get("ids", []) if str(i).isdigit()))
    if not ids:
        return jsonify(ok=False, error="Keine USDB-Songs gewählt"), 400
    # loading a song again while its last download or build still runs: both touch the same files (WinError 32)
    job = usdbdl.USDBDownloadJob(cfg, ids, video=b.get("video", True), force=bool(b.get("force")))
    with USDB_BUSY_LOCK:
        busy = [i for i in ids if i in USDB_BUSY and _usdb_busy(USDB_BUSY[i])]
        if not busy:
            USDB_BUSY.update(dict.fromkeys(ids, job))
    if busy:
        consoles.Job.all.pop(job.id, None)
        return jsonify(ok=False, error="Wird gerade schon geladen oder gebaut: USDB " + ", ".join(map(str, busy))), 409
    force = bool(b.get("force"))
    if force:  # update: keep the current .txt (own GAP/text edits) before it is replaced
        known = usdbupdates.local_songs(cfg)
        bdir = store.backups() / "ultrastar"
        bdir.mkdir(parents=True, exist_ok=True)
        for i in ids:
            for txt in (known[i].glob("*.txt") if i in known else []):
                shutil.copy2(txt, bdir / f"{txt.stem}_vor-USDB-Update_{time.strftime('%Y%m%d-%H%M%S')}.txt")
    targets = [c for c in b.get("targets", []) if c in console_ids()]

    def after(j):
        if j.folders:  # quality info for the new songs (rating, songcheck, comments), version = now
            usdbinfo.USDBInfoJob(cfg, list(j.folders), refresh=True)._run()  # _run: marks it finished
            root = library.path(cfg["ultrastar_dir"])
            usdbupdates.mark_downloaded([root / n for n in j.folders])
        wl = store.load("wishlist", [])
        for w in wl:
            if (w.get("usdb") or {}).get("id") in ids:
                w["downloaded"] = time.time()
        store.save("wishlist", wl)
        reload_pc()
        names = set(j.folders)
        new = [s for s in songs().values() if Path(s["sources"].get("ultrastar", {}).get("folder", "")).name in names]
        # a console target needs the build too: new UltraStar songs get their song id (PS4 45xxx / PS3 60xxx) there
        if (b.get("build") or targets) and j.folders:
            items = [(s, "ultrastar") for s in new if (force or not s["pkg"])
                     and not s["sources"]["ultrastar"].get("duet")]
            if items:
                rollout_to = [c for c in b.get("rollout", []) if c in console_ids()] or None
                title = (f"{len(items)} USDB-Updates bauen und ersetzen" if rollout_to
                         else f"{len(items)} neue USDB-Songs als PS4-Paket bauen")
                j.next = start_build(items, title, targets, rollout_to).id
                j.log.append(f"Paketbau gestartet: {len(items)} Songs")
            ready = [s["id"] for s in new if s["pkg"] and not force]  # loaded again but already built
            if targets and ready:
                j.nexts = deploy(ready, targets, "USDB")
    job.after = after
    return jsonify(ok=True, job=job.start().id)


@app.get("/api/usdb/updates")
def api_usdb_updates():
    """Songs with a newer version on USDB: [{usdb, id, artist, title, on: {console: state}}]."""
    out = []
    for s in songs().values():
        u = s.get("usdb") or {}
        if u.get("update"):
            out.append({"usdb": u["id"], "id": s["id"], "artist": s["artist"], "title": s["title"]})
    return jsonify(ok=True, songs=out)


@app.post("/api/usdb/update")
def api_usdb_update():
    """Take over new USDB versions: download again (old .txt backed up), rebuild, then replace on the consoles that
    have the song ({"ids": [usdb ids] (default: all with an update), "consoles": [...] (default: all enabled)})."""
    b = request.get_json(force=True)
    want = {int(i) for i in b.get("ids", []) if str(i).isdigit()}
    ids = [u["id"] for s in songs().values() if (u := s.get("usdb") or {}).get("update")
           and (not want or u["id"] in want)]
    if not ids:
        return jsonify(ok=False, error="Keine Songs mit neuer USDB-Version"), 400
    cids = [c for c in (b.get("consoles") or [c["id"] for c in consoles.active(cfg)]) if c in console_ids()]
    with app.test_request_context(json={"ids": ids, "force": True, "build": True, "video": True, "rollout": cids}):
        return api_usdb_download()


@app.post("/api/ps4/replace_run")
def api_ps4_replace_run():
    """Replace the packages noted for a PS4 (after updates). SingStar must be closed."""
    cid = request.get_json(force=True).get("console")
    if cid not in console_ids():
        abort(404)
    repl = store.load("ps4_replace", {})
    ss, d = songs(), consoles.load(cid) or {}
    items = [ss[i] for i in repl.get(cid, []) if i in ss and ss[i]["pkg"] and str(i) in d.get("installed", {})]
    if not items:
        repl.pop(cid, None)
        store.save("ps4_replace", repl)
        return jsonify(ok=False, error="Nichts zu ersetzen (Songs nicht mehr installiert?)"), 400
    if deploy_busy(cid):
        return jsonify(ok=False, error="Für diese PS4 läuft schon ein Auftrag"), 409
    job = consoles.ReplaceAllJob(cfg, items, cid)

    def done(sid):
        r = store.load("ps4_replace", {})
        r[cid] = [i for i in r.get(cid, []) if i != sid]
        if not r[cid]:
            r.pop(cid)
        store.save("ps4_replace", r)
    job.on_done = done
    job.after = reload_pc
    return jsonify(ok=True, job=job.start().id)


@app.post("/api/usdb/check")
def api_usdb_check():
    """Look for newer USDB versions of downloaded songs now."""
    try:
        found = usdbupdates.check(cfg)
    except usdb.UsdbError as e:
        return jsonify(ok=False, error=str(e)), 400
    reload_pc()
    return jsonify(ok=True, found=found, last_check=store.load(usdbupdates.STATE, {}).get("last_check"))


@app.get("/api/usdb/check")
def api_usdb_check_state():
    return jsonify(store.load(usdbupdates.STATE, {}))


@app.post("/api/usdb/info")
def api_usdb_info():
    """Fetch USDB quality info for all UltraStar songs from USDB (missing only, or all with refresh)."""
    job = usdbinfo.USDBInfoJob(cfg, refresh=bool(request.get_json(force=True).get("refresh")))
    job.after = reload_pc
    return jsonify(ok=True, job=job.start().id)


def mister_target(b: dict) -> dict:
    cid = b.get("console")
    if cid not in console_ids() or consoles.get(cfg, cid)["type"] != "mister":
        abort(404)
    return consoles.get(cfg, cid)


@app.post("/api/mister/export")
def api_mister_export():
    """Convert UltraStar songs and transfer them to the MiSTer: {ids, consoles, restart}."""
    b = request.get_json(force=True)
    ss = songs()
    items = [ss[i] for i in b.get("ids", []) if i in ss and mister.source(ss[i])]
    if not items:
        return jsonify(ok=False, error="Keine UltraStar-Songs ausgewählt (der MiSTer spielt nur UltraStar-Songs)"), 400
    cids = targets(b, "mister")
    busy = [consoles.name(cfg, c) for c in cids if deploy_busy(c)]
    if busy:
        return jsonify(ok=False, error=f"Für {', '.join(busy)} läuft schon ein Auftrag"), 409
    jobs = []
    for cid in cids:
        job = mister.ExportJob(cfg, cid, items, restart=b.get("restart", True))
        job.library = ss
        job.after = reload_pc
        jobs.append(job.start().id)
    if not jobs:
        return jsonify(ok=False, error="Kein MiSTer eingerichtet"), 400
    return jsonify(ok=True, job=jobs[0], jobs=jobs, skipped=len(b.get("ids", [])) - len(items))


@app.post("/api/mister/remove")
def api_mister_remove():
    b = request.get_json(force=True)
    ss = songs()
    items = [ss[i] for i in b.get("ids", []) if i in ss and mister.source(ss[i])]
    jobs = [mister.RemoveJob(cfg, cid, items, restart=b.get("restart", True)).start().id
            for cid in targets(b, "mister") if items]
    return jsonify(ok=bool(jobs), job=jobs[0] if jobs else None, jobs=jobs,
                   error=None if jobs else "Nichts zu entfernen")


@app.get("/api/mister/profile")
def api_mister_profile():
    """After a profile change: how many ticked songs on this console need another video, and how many of them have to be
    converted ("ready": a fitting file is on the PC already). Starts nothing."""
    c = mister_target({"console": request.args.get("console")})
    p, sent, ss = mister.profile(c), store.load(f"mister_{c['id']}", {}), songs()
    items = [ss[r["id"]] for r in merged() if r["id"] in ss
             and (x := (r.get("cells") or {}).get(c["id"])) and x["want"] and x["have"]
             and mister.source(ss[r["id"]]) and mister.profile_stale(sent.get(str(r["id"])), p)]
    return jsonify(ok=True, label=p.label, peak=p.peak, **mister.profile_preview(c, items))


@app.post("/api/mister/restart")
def api_mister_restart():
    c = mister_target(request.get_json(force=True))
    ok, out = mister.restart(c)
    store.log("mister-restart", f"{c['name']}: StarCore neu gestartet" if ok
              else f"{c['name']}: Neustart fehlgeschlagen", console=c["id"])
    return jsonify(ok=ok, out=out, error=None if ok else (out or "Neustart fehlgeschlagen"))


@app.route("/api/settings", methods=["GET", "POST"])
def api_settings():
    if request.method == "POST":
        b = request.get_json(force=True)
        st = store.load("settings", {})
        mister_pw = {}
        if isinstance(b.get("consoles"), list):
            try:
                st["consoles"] = clean_consoles(b["consoles"], mister_pw)
            except ValueError as e:
                return jsonify(ok=False, error=str(e)), 400
            st.pop("ps4", None)
            st.pop("ps3", None)
        move = None
        if isinstance(b.get("external"), dict) and cfg.get("library_root"):  # sources outside the library folder
            ext = {}
            for k, v in b["external"].items():
                v = (v or "").strip().strip('"')
                if k not in library.PATH_KEYS or not v:
                    continue
                if not Path(v).is_absolute():
                    return jsonify(ok=False, error=f"{storage.LABEL[k]}: bitte einen vollständigen Pfad angeben"), 400
                ext[k] = v
            st.setdefault("paths", {})["external"] = ext
        if isinstance(b.get("paths"), dict) and not cfg.get("library_root"):  # old single folders
            old_paths = dict(st.get("paths", {}))
            st["paths"] = {k: v.strip() for k, v in b["paths"].items()
                           if k in (*library.PATH_KEYS, "pkg_root") and isinstance(v, str) and v.strip()}
            old_root = Path(old_paths.get("pkg_root") or library.ROOT / "build")
            new_root = Path(st["paths"].get("pkg_root") or library.ROOT / "build")
            if b.get("move_pkgs") and old_root.resolve() != new_root.resolve():
                move = (old_root, new_root)
        if b.get("adrs") in ("full", "nodemucs", "off"):
            st["adrs"] = b["adrs"]
        if isinstance(b.get("versions"), dict):  # Fassungen: options per target (manager/versions.py)
            try:
                st["versions"] = versions.clean(b["versions"])
            except (TypeError, ValueError):
                return jsonify(ok=False, error="Lautheit: bitte eine Zahl wie -12 angeben"), 400
            for k in ("ps3_keep", "mister_normalize", "disc_crf"):  # old single settings, now in "versions"
                st.pop(k, None)
        if b.get("lang") in ("de", "en"):
            st["lang"] = b["lang"]
        if b.get("ps3_dir"):
            st["ps3_dir"] = b["ps3_dir"].strip()
        if b.get("mister_dir"):
            st["mister_dir"] = b["mister_dir"].strip()
        store.save("settings", st)
        for cid, pw in mister_pw.items():
            mister.set_password(cid, pw)
        sec = store.load("secrets", {})
        if "usdb_user" in b:
            sec["usdb_user"] = b["usdb_user"].strip()
        if b.get("usdb_pass"):
            sec["usdb_pass"] = b["usdb_pass"]
        store.save("secrets", sec)
        usdb._session = None
        settings_apply()
        reload_pc()
        if move:
            job = consoles.MoveJob(*move)
            job.after = reload_pc
            job.start()
            return jsonify(ok=True, job=job.id)
    sec = store.load("secrets", {})
    p3 = ps3versions.settings()
    paths = {k: str(library.path(cfg[k])) for k in library.PATH_KEYS}
    paths["pkg_root"] = cfg["pkg_root"]
    return jsonify({"consoles": consoles_info(), "disc_crf": discpack.crf(), "adrs": store.load("settings", {}).get("adrs", "full"), "usdb_user": sec.get("usdb_user", ""),
                    "usdb_pass_set": bool(sec.get("usdb_pass")), "ps3_keep": p3["keep"], "ps3_dir": p3["dir"],
                    "ps3_usage": ps3versions.usage(), "paths": paths, "mister_dir": mister.settings()["dir"],
                    "storage": storage.current(), "versions": versions.get(), "versions_fixed": versions.FIXED,
                    "video_profiles": [{"key": p.key, "label": p.label, "note": p.note, "peak": p.peak}
                                       for p in video_profiles.PROFILES.values()],
                    "video_peak_range": video_profiles.PEAK_RANGE,
                    "mister_normalize": mister.settings()["normalize"],
                    "lang": store.load("settings", {}).get("lang", "de")})


@app.post("/api/library/open")
def api_library_open():
    """Open or create the library folder {"root", "create": bool}. Without create a new folder only reports what
    would happen ({"need_create": …}); an existing library (with stardex/) is opened right away."""
    b = request.get_json(force=True)
    try:
        r = storage.open_library(b.get("root", ""), bool(b.get("create")))
    except (ValueError, OSError) as e:
        return jsonify(ok=False, error=str(e)), 400
    if "need_create" in r:
        return jsonify(ok=True, need_create=r["need_create"])
    job = r.get("job")
    if job:
        def after():
            settings_apply()
            reload_pc()
        job.after = after
        job.start()
    else:
        settings_apply()
        reload_pc()
    return jsonify(ok=True, job=job.id if job else None, root=r.get("opened") or r.get("created"))


@app.get("/api/tools")
def api_tools():
    import fetch_tools
    return jsonify(fetch_tools.status())


@app.post("/api/tools/fetch")
def api_tools_fetch():
    return jsonify(ok=True, job=consoles.FetchToolsJob().start().id)


def clean_consoles(items: list, passwords: dict | None = None) -> list[dict]:
    """Validate the console list from the settings dialog. Ids stay stable (cache, backups, favourites);
    a new console gets "ps4"/"ps3" if free (matches the data from the time with one console each), else ps4-2 …"""
    out, used = [], {str(x.get("id")) for x in items if x.get("id")}
    for x in items:
        t = x.get("type")
        if t not in consoles.TYPES:
            raise ValueError(f"Unbekannter Konsolentyp: {t}")
        host = str(x.get("host", "")).strip()
        if not host:
            raise ValueError("Jede Konsole braucht eine IP-Adresse")
        cid = str(x.get("id") or "").strip()
        if not re.fullmatch(r"[a-z0-9_-]{1,30}", cid) or any(o["id"] == cid for o in out):
            cid, n = t, 1
            while cid in used:
                n += 1
                cid = f"{t}-{n}"
            used.add(cid)
        try:
            port = int(x.get("port") or consoles.DEFAULT_PORT[t])
        except ValueError:
            raise ValueError(f"Port ungültig: {x.get('port')}") from None
        c = {"id": cid, "type": t, "name": str(x.get("name") or "").strip() or f"{t.upper()} {host}",
             "host": host, "port": port, "enabled": bool(x.get("enabled", True))}
        if t == "mister":  # FTP login (password -> secrets.json, never settings.json) and the library folder
            c["user"] = str(x.get("user") or "root").strip()
            r = mister.root({"root": str(x.get("root") or "")})
            if not r.startswith("/"):
                raise ValueError(f"MiSTer-Songordner muss ein absoluter Pfad sein: {r}")
            c["root"] = r
            c["video_profile"] = x.get("video_profile") or video_profiles.DEFAULT
            if c["video_profile"] not in video_profiles.PROFILES:
                raise ValueError(f"Unbekanntes Videoprofil: {c['video_profile']}")
            c["video_peak"] = video_profiles.check_peak(x.get("video_peak"))
            if x.get("password") and passwords is not None:
                passwords[cid] = str(x["password"])
        if t == "ps4":  # how songs get onto this PS4: PKG (/data/pkg + GoldHEN package installer) or disc pack (GoldHEN patch)
            c["install"] = x.get("install") if x.get("install") in ("pkg", "disc") else "pkg"
        out.append(c)
    return out


@app.get("/api/history")
def api_history():
    return jsonify(store.history())


if __name__ == "__main__":
    settings_apply()
    port = int(os.environ.get("PORT") or cfg.get("http_port", 5077))  # PORT: set by preview tools
    consoles.monitor(cfg, interval=10)
    migrate_pending()
    runners()  # one runner per device (engine.py); new devices get theirs with /api/queue
    consoles.on_tick.append(lambda cid: engine.Runner.all[cid].kick()
                            if cid in engine.Runner.all and engine.Runner.all[cid].status.get("kind") == "offline"
                            else None)  # came online: go on right away
    usdbupdates.background(cfg, on_found=reload_pc)
    threading.Thread(target=songs, daemon=True).start()
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    app.run(host="127.0.0.1", port=port, threaded=True)
