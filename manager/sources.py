"""One rule for where a song's versions come from, and what each target (PS4, PS3, MiSTer) makes of it.

Every song can have several sources (UltraStar folder, PS3 disc, PS3 library, PS2 disc, package taken over from
the PS4). One of them is the song's MASTER: chosen by the user per song (data/source_choice.json) or automatically
by ORDER. Every target uses the master if it can; if the target cannot use it (e.g. an UltraStar duet on the PS3),
it falls back to the next usable source in ORDER and says why.

This module only decides; the converters stay where they are (consoles.BuildJob, ps3write, mister).
"""
import json
import time
from pathlib import Path

import library
import store

ORDER = library.SOURCE_ORDER  # ultrastar > ps3disc > ps3lib > ps2 > ps4pkg
LABEL = {"ultrastar": "UltraStar", "ps3disc": "PS3-Disc", "ps3lib": "PS3-Bibliothek", "ps2": "PS2-Disc",
         "ps4pkg": "PS4-Paket (übernommen)", "pkg": "fertiges PS4-Paket", "ps3ver": "gespeicherte PS3-Fassung"}
CHOICE = "source_choice"  # store file: {"<song id>": source}


def choices() -> dict:
    return store.load(CHOICE, {})


def set_choice(sid: int, src: str | None):
    c = choices()
    if src:
        c[str(sid)] = src
    else:
        c.pop(str(sid), None)
    store.save(CHOICE, c)


def skipped(s: dict, k: str) -> bool:
    """Source left out. A PS2 disc song skipped because the PS3 library has it counts again when that copy is a
    weak re-encode (manager/mediacheck.py): the disc has the original video."""
    v = s["sources"].get(k) or {}
    if not v.get("skip"):
        return False
    import mediacheck
    return not (k == "ps2" and v["skip"] == "in der PS3-Bibliothek" and mediacheck.lib_weak(s))


def usable(s: dict) -> list[str]:
    """Sources with notes + media that can be read, in ORDER."""
    out = []
    for k in ORDER:
        v = s["sources"].get(k)
        if not v or skipped(s, k):
            continue
        if k == "ultrastar" and not (v.get("exists") and v.get("txt")):
            continue
        out.append(k)
    return out


def master(s: dict, chosen: dict | None = None) -> tuple[str | None, bool]:
    """(master source, chosen by the user?)."""
    u = usable(s)
    want = (choices() if chosen is None else chosen).get(str(s["id"]))
    if want in u:
        return want, True
    if u and u[0] == "ps3lib":  # a weak re-encode in the PS3 library makes way for a clearly better source
        import mediacheck
        better = mediacheck.better_source(s, mediacheck.source_info(s, "ps3lib"), u[1:])
        if better:
            return better, False
    return (u[0] if u else None), False


def _pick(s: dict, allowed: list[str]) -> str | None:
    """Master if the target allows it, else the first allowed source in ORDER."""
    m = s.get("master")
    if m in allowed:
        return m
    return next((k for k in ORDER if k in allowed), None)


# ---------------------------------------------------------------- per target
def ps4_build(s: dict, want: str | None = None) -> str | None:
    """Source a PS4 package is built from. Taken-over PS4 packages are finished packages, nothing to build."""
    allowed = [k for k in usable(s) if k != "ps4pkg"]
    if want in allowed:
        return want
    return _pick(s, allowed)


def pick_pkg(s: dict) -> dict | None:
    """The package that goes to the PS4: the one built from the master, else the first in ORDER."""
    m = s.get("master")
    if m in s["pkgs"]:
        return s["pkgs"][m] | {"source": m}
    return next((s["pkgs"][k] | {"source": k} for k in ORDER if k in s["pkgs"]), None)


def ps3_allowed(s: dict) -> list[str]:
    us = s["sources"].get("ultrastar", {})
    out = []
    if us.get("txt") and not us.get("duet") and s["id"] > 0:
        out.append("ultrastar")
    if "ps3disc" in s["sources"]:
        out.append("ps3disc")
    if "ps2" in s["sources"] and not skipped(s, "ps2"):
        out.append("ps2")
    if "ps4pkg" in s["sources"]:
        out.append("ps4pkg")
    return out  # ps3lib: the song comes from the PS3 library, it is there already


def ps3(s: dict) -> str | None:
    """Source the PS3 version is built from (None: nothing to build)."""
    return _pick(s, ps3_allowed(s))


def mister_candidates(s: dict) -> dict[str, dict]:
    """{source: mister.source()-style dict} for every way a MiSTer (UltraStar) folder can be made."""
    srcs, out = s.get("sources", {}), {}
    us = srcs.get("ultrastar")
    if us and us.get("exists") and us.get("txt"):
        out["ultrastar"] = {"kind": "ultrastar", "folder": us["folder"], "txt": us["txt"]}
    for k in ("ps3disc", "ps3lib"):  # original SingStar media
        if srcs.get(k, {}).get("dir") and not srcs[k].get("skip"):
            out[k] = {"kind": "singstar", "via": k, "dir": srcs[k]["dir"]}
    if srcs.get("ps4pkg"):
        out["ps4pkg"] = {"kind": "singstar", "via": "ps4pkg",
                         "dir": str(Path(srcs["ps4pkg"]["pack"]) / str(srcs["ps4pkg"]["id"]))}
    if s.get("pkg") and s["id"] > 0:  # our own PS4 package (e.g. PS2 song: the disc melody is inside the ISO)
        out["pkg"] = {"kind": "singstar", "via": "pkg", "dir": None}
    return out


def _ps3ver(s: dict, kept: set | None = None) -> dict | None:
    if not s.get("ps3_id"):
        return None
    import ps3versions
    if kept is not None:
        d = Path(ps3versions.settings()["dir"]) / str(s["ps3_id"]) if s["ps3_id"] in kept else None
    else:
        d = ps3versions.stored(s["ps3_id"])
    return {"kind": "singstar", "via": "ps3ver", "dir": str(d)} if d else None


def mister(s: dict, kept: set | None = None) -> dict | None:
    """kept: ps3 ids with a stored PS3 version (formats_all lists them once instead of one stat per song)."""
    c = mister_candidates(s)
    m = s.get("master")
    if m in c:
        return c[m]
    if m and s.get("pkg") and s["pkg"]["source"] == m and "pkg" in c:
        return c["pkg"]  # master without readable melody (PS2): its PS4 package
    for k in (*ORDER, "pkg"):
        if k in c:
            return c[k]
    return _ps3ver(s, kept)  # last resort, needs a file check


def mister_src_key(src: dict | None, s: dict) -> str | None:
    """mister source dict -> source key for display ("pkg" counts as the source the package was built from)."""
    if not src:
        return None
    if src["kind"] == "ultrastar":
        return "ultrastar"
    if src["via"] == "pkg":
        return s["pkg"]["source"] if s.get("pkg") else "pkg"
    return src["via"]


# ---------------------------------------------------------------- built versions: up to date?
def signature(s: dict, src: str) -> dict | None:
    """Size + modification time of the files a version is built from. Only UltraStar folders change after the
    import (GAP edited, new USDB version); SingStar discs, ISOs and packages stay as they are: None."""
    if src != "ultrastar":
        return None
    if "_sig" in s:  # once per library build (formats_all asks for every target)
        return s["_sig"]
    us = s["sources"].get("ultrastar", {})
    out = {}
    for k in ("txt", "audio", "video", "cover"):
        if us.get(k):
            try:
                st = Path(us[k]).stat()
                out[Path(us[k]).name] = [st.st_size, int(st.st_mtime)]
            except OSError:
                out[Path(us[k]).name] = None
    if s.get("_sig_cache"):
        s["_sig"] = out
    return out


def write_build(meta: Path, s: dict, src: str, target: str):
    """build.json next to / inside a built version: which source, the source files and the options
    (manager/versions.py: loudness, video size) at build time."""
    import versions
    try:
        meta.write_text(json.dumps({"source": src, "song": s["id"], "sig": signature(s, src),
                                    "opts": versions.opts(target, src), "time": int(time.time())},
                                   ensure_ascii=False), "utf-8")
    except OSError:
        pass


def _opts_text(o: dict) -> str:
    parts = []
    if "loudness" in o:
        parts.append("Lautheit " + ("unverändert" if o["loudness"] is None else f"{o['loudness']:g} LUFS"))
    if "video" in o:
        parts.append(f"Video bis {o['video']}p")
    return ", ".join(parts)


def stale(s: dict, src: str, built: Path, meta: Path, target: str, v: dict | None = None,
          has_meta: bool | None = None) -> str | None:
    """Why the version is outdated, or None: built with other options (build.json "opts"; versions without them
    were built with versions.OLD), or the source changed since (build.json "sig"; without build.json: a source file
    newer than the built file). has_meta False: known that there is no build.json (saves a file access)."""
    import versions
    old = None
    if has_meta is not False:
        try:
            old = json.loads(meta.read_text("utf-8"))
        except (OSError, ValueError):
            old = None
    now_o = versions.opts(target, src, v)
    was_o = (old or {}).get("opts") or versions.old_opts(target, src)
    if was_o != now_o:
        was_rest = {k: x for k, x in was_o.items() if k != "audio"}
        now_rest = {k: x for k, x in now_o.items() if k != "audio"}
        if was_rest == now_rest and now_o.get("audio"):  # only the converter got better: say what changed
            return "mit älterer StarDex-Version gebaut – neu: " + versions.audio_note(now_o["audio"])
        return f"gebaut mit {_opts_text(was_o)}, eingestellt: {_opts_text(now_o)}"
    now = signature(s, src)
    if not now:
        return None
    if old is not None:
        return f"{LABEL[src]} seit dem Bau geändert" if old.get("source") == src and old.get("sig") != now else None
    try:
        t = built.stat().st_mtime
    except OSError:
        return None
    return f"{LABEL[src]} seit dem Bau geändert" if any(x and x[1] > t + 2 for x in now.values()) else None


def pkg_meta(pkg_file: str | Path) -> Path:
    return Path(str(pkg_file) + ".build.json")


# ---------------------------------------------------------------- overview
def _context() -> dict:
    """Directory listings formats() needs, read once for the whole library."""
    import mister as mister_mod
    import ps3versions
    root3 = Path(ps3versions.settings()["dir"])
    kept = {int(d.name) for d in root3.iterdir() if d.name.isdigit() and (d / "video.mp4").exists()}         if root3.is_dir() else set()
    rootm = Path(mister_mod.settings()["dir"])
    built = {d.name for d in rootm.iterdir() if (d / "stardex_mister.json").exists()} if rootm.is_dir() else set()
    import versions
    pkg_metas = set()  # build.json of PS4 packages, listed once (most older packages have none)
    for d in library.load_config()["pkg_dirs"].values():
        pkg_metas |= {str(f) for f in (Path(d) / "pkgs").glob("*.pkg.build.json")}
    return {"ps3_kept": kept, "ps3_root": root3, "mister_built": built, "v": versions.get(), "pkg_metas": pkg_metas}


def formats_all(songs: dict[int, dict]):
    """s["fmt"] = formats(s) for every song (library.build, after master/pkg/dupes are known)."""
    ctx = _context()
    for s in songs.values():
        s["_sig_cache"] = True  # signature() computed once per song here; a build writes it fresh (no cache)
        s["fmt"] = formats(s, ctx)
        s.pop("_sig_cache", None)
        s.pop("_sig", None)


def formats(s: dict, ctx: dict | None = None) -> dict:
    """Per target: {"src": source it is (or would be) made from, "state": ..., "why": text}.
    states: "built" (version on the PC), "other" (built, but from another source than it would be now),
    "stale" (built from this source, but the source changed since),
    "native" (the source is already in that format), "buildable", "none" (not possible)."""
    out = {}
    ctx = ctx or _context()
    m = s.get("master")
    # PS4
    want = ps4_build(s)
    p = s.get("pkg")
    if p and want and p["source"] != want and p["source"] != "ps4pkg":
        out["ps4"] = {"src": p["source"], "state": "other",
                      "why": f"Paket aus {LABEL[p['source']]}, neu bauen aus {LABEL[want]}"}
    elif p and p["source"] != "ps4pkg" and (why := stale(s, p["source"], Path(p["file"]), pkg_meta(p["file"]), "ps4",
                                                         ctx["v"], str(pkg_meta(p["file"])) in ctx["pkg_metas"])):
        out["ps4"] = {"src": p["source"], "state": "stale", "why": why}
    elif p:
        out["ps4"] = {"src": p["source"], "state": "native" if p["source"] == "ps4pkg" else "built"}
    elif want:
        out["ps4"] = {"src": want, "state": "buildable"}
    else:
        out["ps4"] = {"src": None, "state": "none", "why": "keine verwendbare Quelle"}
    # PS3
    src3 = ps3(s)
    if src3 == "ps3disc":
        out["ps3"] = {"src": src3, "state": "native"}  # disc songs are copied as they are
    elif src3:
        d = ctx["ps3_root"] / str(s["ps3_id"]) if s.get("ps3_id") in ctx["ps3_kept"] else None
        out["ps3"] = {"src": src3, "state": "built" if d else "buildable"}
        if d and (d / "entry.json").exists():
            try:
                was = json.loads((d / "entry.json").read_text("utf-8")).get("source")
            except ValueError:
                was = None
            if was and was != src3:
                out["ps3"] = {"src": was, "state": "other",
                              "why": f"PS3-Fassung aus {LABEL.get(was, was)}, neu bauen aus {LABEL[src3]}"}
            elif why := stale(s, src3, d / "entry.json", d / "build.json", "ps3", ctx["v"]):
                out["ps3"] = {"src": src3, "state": "stale", "why": why}
    elif "ps3lib" in s["sources"]:
        out["ps3"] = {"src": "ps3lib", "state": "native"}
    else:
        out["ps3"] = {"src": None, "state": "none",
                      "why": "UltraStar-Duett (kann die PS3 nicht)" if s["sources"].get("ultrastar", {}).get("duet")
                      else "keine verwendbare Quelle"}
    if out["ps3"]["src"] and m and out["ps3"]["src"] != m and m != "ps3lib" and "why" not in out["ps3"]:
        out["ps3"]["why"] = (f"{LABEL[m]}-Duett kann die PS3 nicht" if m == "ultrastar"
                             else f"{LABEL[m]} geht für die PS3 nicht")
    # MiSTer
    import mister as mister_mod
    src = mister(s, ctx["ps3_kept"])
    key = mister_src_key(src, s)
    if not src:
        out["mister"] = {"src": None, "state": "none",
                         "why": "PS2-Song: erst PS4-Paket bauen" if "ps2" in s["sources"] else "keine verwendbare Quelle"}
    else:
        built = mister_mod.folder_name(s) in ctx["mister_built"]
        out["mister"] = {"src": key, "state": "built" if built else "buildable"}
        if built:
            d = mister_mod.out_dir(s)
            if why := stale(s, key, d / "stardex_mister.json", d / "build.json", "mister", ctx["v"]):
                out["mister"].update(state="stale", why=why)
        if m and key != m:
            out["mister"]["why"] = f"{LABEL[m]} geht für den MiSTer nicht"
    return out
