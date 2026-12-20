"""Which song should be on which device, and what is to do to get there ("Abgleichen").

The user ticks per song and console whether it should be there (store "selection": {"want": {console id: [song
ids]}, "ask": {console id: bool}}). A console that has no selection yet gets what is on it now, at the first read,
so nothing changes by itself. Ticks only change the selection; building, transferring and removing happen when the
user runs "Abgleichen" (app.sync_run), after a preview grouped by kind: + add, ~ replace, − remove.

One cell per song and console: cell(...) gives what does not depend on the tick ({"have", "can", "keep", "why"}),
state(cell, want) the state shown, the same rule as in index.html (cellK):
  missing  ticked, not there                     ok      ticked, there and up to date
  stale    ticked, there, but outdated            wait    ticked, on its way (PS4: in /data/pkg or queued for the disc pack)
  problem  ticked, last transfer failed           extra   not ticked, still there: removed when syncing
  none     not ticked, not there                  na      cannot go there (reason in "why")
"""
import json
from pathlib import Path

import store

STORE = "selection"
HAVE = {"installed", "disc", "yes", "leaving"}  # leaving: in the uploaded disc pack, but no longer in its song list
WAIT = {"pending", "queued"}
TODO = ("missing", "stale", "extra")


def load() -> dict:
    d = store.load(STORE, {})
    d.setdefault("want", {})
    d.setdefault("ask", {})
    return d


def wanted(cid: str) -> set[int] | None:
    w = load()["want"].get(cid)
    return None if w is None else set(w)


def set_want(cid: str, ids: list[int], on: bool) -> int:
    d = load()
    cur = list(d["want"].get(cid, []))
    have = set(cur)
    if on:
        cur += [i for i in ids if i not in have]
    else:
        drop = set(ids)
        cur = [i for i in cur if i not in drop]
    d["want"][cid] = cur
    store.save(STORE, d)
    return len(cur)


def set_ask(cid: str, on: bool):
    d = load()
    d["ask"][cid] = bool(on)
    store.save(STORE, d)


def ensure(rows: list[dict], cids: list[str]):
    """Consoles read for the first time (cids: the read ones): what is on them (or on its way) is added to the
    selection, so nothing gets removed by itself. Songs ticked before the first read (a new, still unread console)
    stay ticked. "seeded" lists the consoles done."""
    d = load()
    if "seeded" not in d:  # selections from before "seeded" existed were all made from a read console
        d["seeded"] = list(d["want"])
    new = [c for c in cids if c not in d["seeded"]]
    if not new:
        if "seeded" not in store.load(STORE, {}):
            store.save(STORE, d)
        return
    for cid in new:
        before = d["want"].get(cid, [])
        on = [r["id"] for r in rows if (r.get("on") or {}).get(cid) in HAVE | WAIT and r["id"] not in set(before)]
        d["want"][cid] = before + on
        d["seeded"].append(cid)
        store.log("sync", f"Auswahl für {cid} angelegt: {len(on)} Songs, die schon drauf sind"
                          + (f", dazu {len(before)} vorher ausgewählte" if before else ""), console=cid)
    store.save(STORE, d)


WAIT_WHY = {"pending": "liegt in /data/pkg – mit dem GoldHEN-Paket-Installer installieren",
            "queued": "fürs Disc-Pack vorgemerkt – wird übertragen, sobald die PS4 erreichbar ist"}


def ps3_built_time(ps3_dir: Path | None, ps3_id) -> float | None:
    """When the kept PS3 version on the PC was built (its build.json), None without one."""
    if not ps3_dir or not ps3_id:
        return None

    def read():
        try:
            return float(json.loads((ps3_dir / str(ps3_id) / "build.json").read_text("utf-8"))["time"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
    import engine
    return engine.cached(("ps3built", str(ps3_dir), ps3_id), read)


def ps3_outdated(s: dict, written: dict, ps3_dir: Path | None = None) -> str | None:
    """Why the PS3's copy of the song is old although the version on the PC is not (None: it is current).
    1. StarDex wrote the song (stardex/ps3_written.json), but the kept PS3 version in ps3_dir was built later – e.g.
       rebuilt by a sync whose upload then failed (16.12.: webMAN "421", 193 songs stayed old on the PS3).
    2. Like a PS4 package from another source ("other"): the PS3 still has its library copy (StarDex never wrote the
       song), the song's PS3 version now comes from another source (its master), and that copy is a re-encode
       (SingStar Toolbox, earlier conversions; manager/mediacheck.py). Sony originals always stay, and so does a
       copy not measured yet."""
    import mediacheck
    import sources
    if str(s.get("ps3_id")) in written:
        w = written[str(s.get("ps3_id"))] or {}
        built = ps3_built_time(ps3_dir, s.get("ps3_id"))
        if built and w.get("time") and built > w["time"] + 5:
            return "am PC neu gebaut, auf der PS3 noch die ältere Fassung (Übertragung damals nicht fertig geworden)"
        return None
    src = ((s.get("fmt") or {}).get("ps3") or {}).get("src")
    if not src or src == "ps3lib" or "ps3lib" not in s.get("sources", {}):
        return None
    lib = mediacheck.source_info(s, "ps3lib")
    if not lib or lib["sony"]:
        return None
    return (f"auf der PS3 die umgewandelte Kopie aus der PS3-Bibliothek ({mediacheck.describe(lib)}) – "
            f"wird aus {sources.LABEL[src]} neu gebaut")


def cell(on: str | None, fmt: dict | None, noted_replace: bool = False, outdated: str | None = None) -> dict:
    """What a cell shows apart from the tick. on: the console state from app.merged (installed, pending, disc,
    queued, leaving, yes, no, failed, na, nopkg); fmt: sources.formats() of the console's type; outdated: reason why
    this console's copy is old although the version on the PC is not (MiSTer: video profile changed)."""
    if on in HAVE:
        if noted_replace:
            return {"have": "have", "can": True, "keep": "stale", "why": "neues Paket gebaut, auf der PS4 noch die alte Fassung"}
        if outdated:
            return {"have": "have", "can": True, "keep": "stale", "why": outdated}
        if fmt and fmt.get("state") in ("stale", "other"):
            return {"have": "have", "can": True, "keep": "stale", "why": fmt.get("why") or "veraltet"}
        return {"have": "have", "can": True, "keep": "ok", "why": ""}
    if on in WAIT:
        return {"have": "wait", "can": True, "keep": "wait", "why": WAIT_WHY[on]}
    if on == "failed":
        return {"have": "", "can": True, "keep": "problem", "why": "letzte Übertragung fehlgeschlagen – Abgleichen versucht es erneut"}
    if on in ("na", "nopkg") or not fmt or fmt.get("state") == "none":
        why = (fmt or {}).get("why") or ("erst PS4-Paket bauen" if on == "nopkg" else "keine passende Quelle am PC")
        return {"have": "", "can": False, "keep": "na", "why": why}
    return {"have": "", "can": True, "keep": "missing", "why": ""}


def state(c: dict, want: bool) -> str:
    if c["have"]:
        return c["keep"] if want else "extra"
    if not c["can"]:
        return "na"
    if want:
        return c["keep"]  # missing, or problem (failed: tried again when syncing)
    return "none"
