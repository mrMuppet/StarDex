"""Write songs to the PS3 (webMAN FTP, /dev_hdd0/FileSystem/Export).

Per song: <id>/{video.mp4, preview.mp4, melody_4.xml, melody.xml} and textures/page_<id>.jpg are uploaded first;
then songs_4_0.xml, acts_4_0.xml, covers.xml and songlists_4.xml are changed ONCE for all songs of the job:
  songs     - <SONG ID=id> replaced or appended
  acts      - <ACT> for the song's act (id = song id unless taken by another artist)
  covers    - <TPAGE_BIT NAME="cover_<id>" TEXTURE="page_<id>" 256x256>
  songlists - SONG_REF in the Carousel (every song must be there, see singstar_fixer.py)
Every changed list is parsed (must be valid XML, song count as expected) before upload, read back and compared;
the old lists are backed up to data/backups/ps3/ first. SingStar must be restarted to see the changes.
"""
import html
import io
import json
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import consoles
import engine
import library
import ps3versions
import store

EXPORT = consoles.PS3_EXPORT
LISTS = ("songs_4_0.xml", "acts_4_0.xml", "covers.xml", "songlists_4.xml")
TOOLS = library.ROOT / "tools"


def ps3_source(s: dict) -> str | None:
    """Which source a PS3 version is built from: the song's master if the PS3 can use it (manager/sources.py).
    PS3 library songs are on the PS3 already."""
    import sources
    return sources.ps3(s)


def _pkg_loudness(s: dict):
    """Loudness the PS2 song's PS4 package was made for (build.json, else the build report): the PS3 version is
    adapted from it. False: no package, or its level is unknown while the PS3 wants a fixed level (-> convert the
    disc again). None: level unknown, but the PS3 keeps the level anyway."""
    import sources
    import versions
    p = s.get("pkgs", {}).get("ps2")
    if not p or not Path(p["file"]).exists():
        return False
    try:
        o = json.loads(sources.pkg_meta(p["file"]).read_text("utf-8")).get("opts") or {}
        if "loudness" in o:
            level = o["loudness"]
            return False if level is None and versions.get()["ps3"]["loudness"] is not None else level
    except (OSError, ValueError):
        pass
    m = re.search(r"-> (-?[\d.]+) LUFS", str((p.get("report") or {}).get("loudness", "")))
    return float(m.group(1)) if m else -12.0  # packages from before build.json: always -12 LUFS


def build_version(s: dict, src: str, log) -> Path:
    pid = 60000 + (s["id"] - library.songid.CUSTOM_BASE) if s["id"] >= library.songid.CUSTOM_BASE else s["id"]
    keep = ps3versions.stored(pid)
    # a stored version is only reused while its source is unchanged (e.g. GAP edited in the UltraStar .txt since)
    srcfile = {"ultrastar": s["sources"].get("ultrastar", {}).get("txt"),
               "ps2": (s.get("pkgs", {}).get("ps2") or {}).get("file")}.get(src)
    fresh = keep and (keep / "entry.json").exists() and not (
        srcfile and Path(srcfile).exists() and Path(srcfile).stat().st_mtime > (keep / "entry.json").stat().st_mtime)
    import sources
    if fresh and sources.stale(s, src, keep / "entry.json", keep / "build.json", "ps3"):
        fresh = False  # e.g. new USDB version with the same .txt time
    if fresh and json.loads((keep / "entry.json").read_text("utf-8")).get("source") == src:
        log(f"{pid}: gespeicherte PS3-Fassung wird verwendet")
        return keep
    out = ps3versions.work_dir(pid)
    out.parent.mkdir(parents=True, exist_ok=True)
    if src == "ultrastar":
        cmd = ["ultrastar", s["sources"]["ultrastar"]["folder"], str(out), "--ps4-id", str(s["id"])]
    elif src == "ps4pkg":
        cmd = ["ps4pack", s["sources"]["ps4pkg"]["pack"], str(s["id"]), str(out)]
    elif src == "ps3disc":
        cmd = ["ps3disc", s["sources"]["ps3disc"]["export"], str(s["id"]), str(out)]
    elif (pkg_level := _pkg_loudness(s)) is not False:
        # finished PS4 package from the same PS2 song: unpack + adapt (seconds) instead of converting the disc
        # again (minutes, vocal separation). PS2 videos are <= 720p, the picture is copied, the sound raised to PS3 level
        cmd = ["pkg", s["pkgs"]["ps2"]["file"], str(s["id"]), str(out), "--source", "ps2",
               "--pkg-loudness", str(pkg_level if pkg_level is not None else -12.0)]
    else:
        ps2 = s["sources"]["ps2"]
        cmd = ["ps2", ps2["iso"], str(s["id"]), str(out), "--lang", ps2.get("lang", "EN")]
    log(f"{pid}: PS3-Fassung bauen ({src}) …")
    p = subprocess.run([sys.executable, str(TOOLS / "to_ps3.py"), *cmd], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=TOOLS)
    if p.returncode:
        raise RuntimeError((p.stdout + p.stderr).strip().splitlines()[-1])
    sources.write_build(out / "build.json", s, src, "ps3")
    return out


def _nl(text: str) -> str:
    return "\r\n" if "\r\n" in text[:2000] else "\n"


def merge_lists(lists: dict[str, str], entries: list[dict]) -> dict[str, str]:
    songs, acts, covers, sl = (lists[n] for n in LISTS)
    nl = _nl(songs)
    for e in entries:
        pid = e["ps3_id"]
        # act: song's own act id (disc) or the song id, unless another artist uses that id
        aid = e.get("act_id") or pid
        m = re.search(r'<ACT ID="%d">\s*<NAME>(.*?)</NAME>' % aid, acts, re.S)
        if m and html.unescape(m.group(1)).lower() != html.unescape(e["artist"]).lower():
            used = {int(x) for x in re.findall(r'<ACT ID="(\d+)"', acts)}
            aid = max([70000, *used]) + 1
            m = None
        if not m:
            anl = _nl(acts)
            act = (f'  <ACT ID="{aid}">{anl}    <NAME>{e["artist"]}</NAME>{anl}'
                   f'    <NAME_KEY>{e["act_key"]}</NAME_KEY>{anl}  </ACT>{anl}')
            acts = acts.replace("</ACT_SET>", act + "</ACT_SET>", 1)
        block = re.sub(r'(<PERFORMED_BY ID=")[^"]*(">\s*<ACT ID=")[^"]*"', rf'\g<1>{aid}\g<2>{aid}"', e["song"])
        block = "  " + block.replace("\r\n", "\n").replace("\n", nl) + nl
        old = list(re.finditer(r'[ \t]*<SONG ID="%d"[^>]*>.*?</SONG>[ \t]*\r?\n' % pid, songs, re.S))
        if old:
            first = old[0]
            songs = songs[:first.start()] + block + songs[first.end():]
            for o in reversed(list(re.finditer(r'[ \t]*<SONG ID="%d"[^>]*>.*?</SONG>[ \t]*\r?\n' % pid, songs, re.S))[1:]):
                songs = songs[:o.start()] + songs[o.end():]
        else:
            songs = songs.replace("</SONG_SET>", block + "</SONG_SET>", 1)
        cnl = _nl(covers)
        covers = re.sub(r'[ \t]*<TPAGE_BIT NAME="cover_%d"[^>]*/>[ \t]*\r?\n' % pid, "", covers)
        covers = covers.replace("</TPAGE_BIT_SET>", f'  <TPAGE_BIT NAME="cover_{pid}" TEXTURE="page_{pid}" U="0" V="0" '
                                                    f'WIDTH="256" HEIGHT="256"/>{cnl}</TPAGE_BIT_SET>', 1)
        car = re.search(r'<SUBSET Name="Carousel">.*?</SUBSET>', sl, re.S)
        if car and f'SONG_REF ID="{pid}"' not in car.group(0):
            refs = list(re.finditer(r'(\r?\n)([ \t]*)<SONG_REF ID="\d+"></SONG_REF>', car.group(0)))
            at = car.start() + refs[-1].end()  # after the last entry, same line break and indent
            sl = sl[:at] + f'{refs[-1].group(1)}{refs[-1].group(2)}<SONG_REF ID="{pid}"></SONG_REF>' + sl[at:]
    return dict(zip(LISTS, (songs, acts, covers, sl)))


def check_lists(old: dict[str, str], new: dict[str, str], entries: list[dict]) -> None:
    for n in LISTS:
        ET.fromstring(new[n].encode("utf-8"))  # must stay valid XML
    before = set(re.findall(r'<SONG ID="(\d+)"', old["songs_4_0.xml"]))
    after = re.findall(r'<SONG ID="(\d+)"', new["songs_4_0.xml"])
    want = before | {str(e["ps3_id"]) for e in entries}
    if set(after) != want or len(after) != len(set(after)):
        raise RuntimeError("Songliste nach dem Einfügen unplausibel – nichts hochgeladen")


# ---------------------------------------------------------------- remove songs from the PS3
def _drop(text: str, pattern: str) -> str:
    return re.sub(pattern, "", text, flags=re.S)


def remove_from_lists(lists: dict[str, str], pids: set[int]) -> tuple[dict[str, str], list[str]]:
    """Take songs out of the four song lists. -> (new lists, texture names no other cover uses any more).
      songs     - <SONG ID=…> blocks
      acts      - the song's <ACT>, only if no remaining song is performed by it
      covers    - <TPAGE_BIT NAME="cover_<id>">
      songlists - every SONG_REF of the song; a medley that contained it is dropped as a whole (fewer songs than
                  SingStar built it with); DefaultSong gets the first remaining Carousel song if it was one of them"""
    songs, acts, covers, sl = (lists[n] for n in LISTS)
    act_ids = set()
    for pid in pids:
        for m in re.finditer(r'<SONG ID="%d"[^>]*>.*?</SONG>' % pid, songs, re.S):
            act_ids |= set(re.findall(r'<ACT ID="(\d+)"', m.group(0)))
        songs = _drop(songs, r'[ \t]*<SONG ID="%d"[^>]*>.*?</SONG>[ \t]*\r?\n' % pid)
    for aid in act_ids:
        if f'<ACT ID="{aid}"' not in songs:
            acts = _drop(acts, r'[ \t]*<ACT ID="%s">.*?</ACT>[ \t]*\r?\n' % aid)
    textures = set()
    for pid in pids:
        textures |= set(re.findall(r'<TPAGE_BIT NAME="cover_%d"[^>]*TEXTURE="([^"]+)"' % pid, covers))
        covers = _drop(covers, r'[ \t]*<TPAGE_BIT NAME="cover_%d"[^>]*/>[ \t]*\r?\n' % pid)
    textures = sorted(t for t in textures if f'TEXTURE="{t}"' not in covers)
    for m in reversed(list(re.finditer(r'[ \t]*<SUBSET Name="Medley [^"]*"[^>]*>(?:(?!<SUBSET).)*?</SUBSET>[ \t]*\r?\n',
                                       sl, re.S))):
        if any(f'<SONG_REF ID="{pid}">' in m.group(0) for pid in pids):
            sl = sl[:m.start()] + sl[m.end():]
    for pid in pids:
        sl = _drop(sl, r'[ \t]*<SONG_REF ID="%d"></SONG_REF>[ \t]*\r?\n' % pid)
    d = re.search(r'(<SUBSET Name="DefaultSong">\s*<Name_Legacy>[^<]*</Name_Legacy>)(\s*)</SUBSET>', sl)
    if d:  # default song removed: take the first song still in the Carousel
        car = re.search(r'<SUBSET Name="Carousel">.*?<SONG_REF ID="(\d+)">', sl, re.S)
        if car:
            ind = re.search(r'\n([ \t]*)<Name_Legacy>', sl[:d.end()][d.start():]) or None
            nl = _nl(sl)
            pad = ind.group(1) if ind else "      "
            sl = sl[:d.start()] + d.group(1) + f'{nl}{pad}<SONG_REF ID="{car.group(1)}"></SONG_REF>' + d.group(2) \
                + "</SUBSET>" + sl[d.end():]
    return dict(zip(LISTS, (songs, acts, covers, sl))), textures


def check_removed(old: dict[str, str], new: dict[str, str], pids: set[int]) -> None:
    for n in LISTS:
        ET.fromstring(new[n].encode("utf-8"))  # must stay valid XML
    before = set(re.findall(r'<SONG ID="(\d+)"', old["songs_4_0.xml"]))
    after = re.findall(r'<SONG ID="(\d+)"', new["songs_4_0.xml"])
    if set(after) != before - {str(p) for p in pids} or len(after) != len(set(after)):
        raise RuntimeError("Songliste nach dem Entfernen unplausibel – nichts geändert")
    left = {p for p in pids if f'<SONG_REF ID="{p}">' in new["songlists_4.xml"]
            or f'NAME="cover_{p}"' in new["covers.xml"]}
    if left:
        raise RuntimeError(f"Verweise auf {sorted(left)} noch in den Listen – nichts geändert")
    for ref in set(re.findall(r'<SONG_REF ID="(\d+)">', new["songlists_4.xml"])) - set(after):
        if ref in {str(p) for p in pids}:
            raise RuntimeError("Songliste verweist noch auf entfernte Songs – nichts geändert")
    if re.search(r'<SUBSET Name="DefaultSong">\s*<Name_Legacy>[^<]*</Name_Legacy>\s*</SUBSET>', new["songlists_4.xml"]):
        raise RuntimeError("Kein Standard-Song mehr übrig – nichts geändert")


_locks: dict = {}


def _console_lock(cid: str):
    import threading
    return _locks.setdefault(cid, threading.Lock())


class PS3WriteJob(consoles.Job):
    """Write songs to one or more PS3 consoles (console ids). Pipeline: a builder thread makes the PS3 versions,
    each finished song is uploaded right away (to every target console) while the next ones are still being built.
    The song lists (songs_4_0.xml …) are changed once per console at the end, only for songs whose files arrived;
    until then SingStar does not see the new folders, so a cancelled or failed run leaves the PS3 consistent."""

    def __init__(self, cfg: dict, items: list[dict], cids: list[str] | None = None):
        self.cids = cids or ["ps3"]
        where = ", ".join(consoles.name(cfg, c) for c in self.cids)
        super().__init__(f"{len(items)} Songs auf {where} übertragen" if len(items) > 1
                         else f"{items[0]['artist']} – {items[0]['title']} auf {where}")
        self.cfg, self.items = cfg, items
        self.total = len(items) * (1 + len(self.cids))  # one step per song to build + one per song and console
        self.after = None
        self.building = ""

    def _build_all(self, q):
        try:
            for s in self.items:
                if self.cancelled:
                    break
                self.building = f"{s['artist']} – {s['title']}"
                try:
                    d = build_version(s, ps3_source(s), self.log.append)
                    q.put((json.loads((d / "entry.json").read_text("utf-8")), d))
                except Exception as e:  # noqa: BLE001
                    self.errors.append(f"{s['artist']} – {s['title']}: {e}")
                    self.done_bytes += len(self.cids)
                self.done_bytes += 1
        finally:
            self.building = ""
            q.put(None)

    LIST_EVERY = 20  # songs per console between song list updates: an abort loses at most this many entries

    def run(self):
        import queue
        import threading
        # one transfer per PS3 at a time (two at once overload webMAN, 09.10.); a second one waits here
        locks = [_console_lock(c) for c in sorted(self.cids)]
        for lk in locks:
            if not lk.acquire(blocking=False):
                self.current = "wartet auf die laufende Übertragung zu dieser PS3 …"
                lk.acquire()
        try:
            self._run_locked(queue, threading)
        finally:
            for lk in locks:
                lk.release()

    def _run_locked(self, queue, threading):
        q = queue.Queue(maxsize=6)  # keeps the builder a few songs ahead, not the whole list on disk
        threading.Thread(target=self._build_all, args=(q,), daemon=True).start()
        ftps, failed = {}, {}
        pending = {cid: [] for cid in self.cids}  # uploaded, not yet in the song lists
        listed = {cid: [] for cid in self.cids}

        def flush(cid):
            if not pending[cid] or cid not in ftps:
                return
            try:
                self._lists(cid, ftps[cid], pending[cid])
                listed[cid] += pending[cid]
            except Exception as ex:  # noqa: BLE001  stay pending; "Lesen" finds them later (unlisted folders)
                self.errors.append(f"{consoles.name(self.cfg, cid)}: Songlisten: {type(ex).__name__}: {ex}")
            pending[cid] = []
        try:
            while True:
                try:
                    item = q.get(timeout=1)
                except queue.Empty:
                    self.current = f"PS3-Fassung bauen: {self.building}" if self.building else self.current
                    continue
                if item is None:
                    break
                e, d = item
                for cid in self.cids:
                    if cid in failed:
                        self.done_bytes += 1
                        continue
                    try:
                        if cid not in ftps:
                            ftps[cid] = consoles.RetryFtp(consoles.get(self.cfg, cid), timeout=60)
                            ftps[cid].on_wait = lambda t: setattr(self, "current", t)
                        self._upload(cid, ftps[cid], e, d)
                        pending[cid].append(e)
                    except Exception as ex:  # noqa: BLE001  this console is skipped from now on
                        failed[cid] = ex
                        self.errors.append(f"{consoles.name(self.cfg, cid)}: {type(ex).__name__}: {ex}")
                    self.done_bytes += 1
                    if len(pending[cid]) >= self.LIST_EVERY:
                        flush(cid)
                ps3versions.after_upload(e["ps3_id"])
            for cid in self.cids:  # the rest (also songs uploaded before a console failed)
                flush(cid)
        finally:
            for f in ftps.values():
                f.close()
        done = store.load("ps3_written", {})
        for cid, entries in listed.items():
            for e in entries:
                old = done.get(str(e["ps3_id"]), {})
                done[str(e["ps3_id"])] = {"time": time.time(), "source": e.get("source"),
                                          "consoles": sorted(set(old.get("consoles", ["ps3"] if old else [])) | {cid})}
        store.save("ps3_written", done)
        for cid in self.cids:
            if listed[cid]:
                try:
                    consoles.scan_ps3(self.cfg, cid)
                except Exception:  # noqa: BLE001
                    pass
        if self.after:
            self.after()

    @staticmethod
    def _stor(ftp, remote: str, local: Path | None = None, data: bytes | None = None):
        def go(f):
            src = open(local, "rb") if local else io.BytesIO(data)
            with src:
                f.storbinary(f"STOR {remote}", src, blocksize=1 << 20)
        ftp.do(go)  # webMAN drops sockets now and then (421) -> RetryFtp reconnects

    def _upload(self, cid: str, ftp, e: dict, d: Path) -> None:
        cname, pid = consoles.name(self.cfg, cid), e["ps3_id"]

        def mkd(f):
            try:
                f.mkd(f"{EXPORT}/{pid}")
            except consoles.ftplib.error_perm:  # exists already
                pass
        self.current = f"{cname}: {e['artist']} – {e['title']} hochladen" +             (f" (baut: {self.building})" if self.building else "")
        ftp.do(mkd)

        def remote_size(path):
            try:
                return ftp.do(lambda f: f.size(path))  # SIZE needs no data connection (webMAN runs out of those)
            except consoles.ftplib.error_perm:
                return None
        skipped = 0
        files = [(f"{EXPORT}/{pid}/{n}", d / n) for n in ("melody_4.xml", "melody.xml", "preview.mp4", "video.mp4")]
        files.append((f"{EXPORT}/textures/page_{pid}.jpg", d / "cover.jpg"))
        for remote, local in files:
            # media already there in the same size (e.g. from a transfer that broke off before the song lists):
            # keep it; the small melody files are always sent (a GAP change can keep their size)
            if local.suffix in (".mp4", ".jpg") and remote_size(remote) == local.stat().st_size:
                skipped += 1
                continue
            self._stor(ftp, remote, local)
        fp = engine.pc_fp_ps3(d, fresh=True)  # check what arrived; it is the fingerprint of the PS3's copy (engine.py)
        for n, size in (fp or {}).items():
            got = remote_size(f"{EXPORT}/{pid}/{n}")
            if got != size:
                raise RuntimeError(f"{pid} {n}: auf der PS3 {got} Bytes statt {size}")
        if fp:
            engine.record(cid, library.songid.ps4_id(pid), fp)
        self.log.append(f"{cname} {pid}: Dateien hochgeladen" + (f" ({skipped} schon vorhanden)" if skipped else ""))

    def _lists(self, cid: str, ftp, entries: list[dict]) -> None:
        cname = consoles.name(self.cfg, cid)
        self.current = f"{cname}: Songlisten aktualisieren"
        old = {n: ftp.do(lambda f, n=n: consoles.retr(f, f"{EXPORT}/{n}")).decode("utf-8") for n in LISTS}
        for n in LISTS:
            consoles.backup(cid, n, old[n].encode("utf-8"))
        new = merge_lists(old, entries)
        check_lists(old, new, entries)
        for n in LISTS:
            if new[n] != old[n]:
                self._stor(ftp, f"{EXPORT}/{n}", data=new[n].encode("utf-8"))
                if ftp.do(lambda f, n=n: consoles.retr(f, f"{EXPORT}/{n}")) != new[n].encode("utf-8"):
                    raise RuntimeError(f"{n}: Kontrolle nach dem Hochladen fehlgeschlagen")
        for e in entries:
            self.done.append(f"{cname}: {e['ps3_id']} {e['artist']} – {e['title']}")
        store.log("ps3-write", f"{len(entries)} Songs auf {cname} übertragen (SingStar neu starten)",
                  songs=[e["ps3_id"] for e in entries], console=cid)

    def state(self) -> dict:
        st = super().state()
        st["unit"] = "Schritte"
        return st


class PS3RemoveJob(consoles.Job):
    """Remove songs from a PS3: first the song lists (backed up, checked, uploaded and read back), so SingStar never
    lists a song without files; then the song folders and covers. SingStar must be restarted. Highscores stay in
    SingStar's own save data (by song id) and are there again if the song comes back."""

    def __init__(self, cfg: dict, cid: str, songs: list[dict]):
        n = len(songs)
        super().__init__(f"{n} Songs von {consoles.name(cfg, cid)} entfernen" if n > 1
                         else f"{songs[0]['artist']} – {songs[0]['title']} von {consoles.name(cfg, cid)} entfernen")
        self.cfg, self.cid, self.songs = cfg, cid, songs  # songs: {ps3_id, artist, title}
        self.cids = [cid]
        self.total = n + 1
        self.after = None

    def run(self):
        lk = _console_lock(self.cid)
        if not lk.acquire(blocking=False):
            self.current = "wartet auf die laufende Übertragung zu dieser PS3 …"
            lk.acquire()
        cname = consoles.name(self.cfg, self.cid)
        ftp = consoles.RetryFtp(consoles.get(self.cfg, self.cid), timeout=60)
        ftp.on_wait = lambda t: setattr(self, "current", t)
        pids = {int(s["ps3_id"]) for s in self.songs}
        try:
            self.current = f"{cname}: Songlisten anpassen"
            old = {n: ftp.do(lambda f, n=n: consoles.retr(f, f"{EXPORT}/{n}")).decode("utf-8") for n in LISTS}
            for n in LISTS:
                consoles.backup(self.cid, n, old[n].encode("utf-8"))
            new, textures = remove_from_lists(old, pids)
            check_removed(old, new, pids)
            for n in LISTS:
                if new[n] != old[n]:
                    PS3WriteJob._stor(ftp, f"{EXPORT}/{n}", data=new[n].encode("utf-8"))
                    if ftp.do(lambda f, n=n: consoles.retr(f, f"{EXPORT}/{n}")) != new[n].encode("utf-8"):
                        raise RuntimeError(f"{n}: Kontrolle nach dem Hochladen fehlgeschlagen")
            self.done_bytes += 1
            self.log.append(f"{cname}: Songlisten ohne {len(pids)} Songs hochgeladen")
            for s in self.songs:  # files: the lists no longer name them, a leftover only costs space
                if self.cancelled:
                    break
                pid = int(s["ps3_id"])
                self.current = f"{cname}: {s['artist']} – {s['title']} löschen"
                try:
                    self._rmdir(ftp, f"{EXPORT}/{pid}")
                    self.done.append(f"{cname}: {pid} {s['artist']} – {s['title']}")
                except Exception as e:  # noqa: BLE001
                    self.errors.append(f"{s['artist']} – {s['title']}: Ordner nicht gelöscht ({e})")
                self.done_bytes += 1
            for t in textures:
                try:
                    ftp.do(lambda f, t=t: f.delete(f"{EXPORT}/textures/{t}.jpg"))
                except consoles.ftplib.error_perm:
                    pass  # no such file
        finally:
            ftp.close()
            lk.release()
        written = store.load("ps3_written", {})
        for pid in pids:
            w = written.get(str(pid))
            if w and self.cid in w.get("consoles", []):
                w["consoles"].remove(self.cid)
                if not w["consoles"]:
                    written.pop(str(pid))
        store.save("ps3_written", written)
        engine.forget(self.cid, [library.songid.ps4_id(p) for p in pids])
        store.log("ps3-remove", f"{len(pids)} Songs von {cname} entfernt (SingStar neu starten)",
                  songs=sorted(pids), console=self.cid)
        try:
            consoles.scan_ps3(self.cfg, self.cid)
        except Exception:  # noqa: BLE001
            pass
        if self.after:
            self.after()

    @staticmethod
    def _rmdir(ftp, path: str):
        try:
            files = ftp.do(lambda f: consoles.names(f, path))
        except consoles.ftplib.error_perm:
            return  # folder not there
        for n in files:
            if n in (".", ".."):
                continue
            ftp.do(lambda f, n=n: f.delete(f"{path}/{n}"))
        ftp.do(lambda f: f.rmd(path))

    def state(self) -> dict:
        st = super().state()
        st["unit"] = "Schritte"
        return st


# ---------------------------------------------------------------- duet-mode crash of Toolbox songs
def _solo_only(melody: str) -> bool:
    """Single-track melody without a Solo 2 part: SingStar's duet/battle mode crashes on it (empty singer list)."""
    return melody.count("<TRACK") < 2 and 'Singer="Solo 2"' not in melody


_candidates: dict = {}


def duet_fix_candidates(cfg: dict, cid: str) -> list[int]:
    """Own (Toolbox) songs on this PS3 whose melody has no Solo 2 part, judged from the PC copy of the PS3 library
    (checked again on the console before writing). Songs StarDex wrote itself already have the split."""
    exp = library.path(cfg["ps3_export_dir"])
    key = str(exp)
    if key not in _candidates:
        ids = set()
        for d in exp.iterdir() if exp.is_dir() else []:
            if d.name.isdigit() and int(d.name) >= 60000 and (d / "melody.xml").exists():
                if _solo_only((d / "melody.xml").read_text("utf-8", errors="replace")):
                    ids.add(int(d.name))
        _candidates[key] = ids
    on = set((consoles.load(cid) or {}).get("dirs", []))
    done = set(store.load(f"duetfix_{cid}", {}).get("fixed", []))
    written = {int(k) for k in store.load("ps3_written", {})}
    return sorted((_candidates[key] & on) - done - written)


def _decode(raw: bytes) -> tuple[str, str]:
    m = re.match(rb'<\?xml[^>]*encoding="([^"]+)"', raw)
    enc = m.group(1).decode() if m else "utf-8"
    try:
        return raw.decode(enc), enc
    except (LookupError, UnicodeDecodeError):
        return raw.decode("latin-1"), "latin-1"


class DuetFixJob(consoles.Job):
    """Give the melodies of Toolbox songs on the PS3 a Solo 1 / Solo 2 / Group split (ps3_to_ps4.add_duet_parts),
    so SingStar's duet and battle modes no longer crash. Only melody.xml / melody_4.xml change; both are backed up
    to data/backups/<console>-melody/ first. SingStar must be restarted."""

    def __init__(self, cfg: dict, cid: str, ids: list[int]):
        super().__init__(f"Duett-Absturz beheben: {len(ids)} Songs auf {consoles.name(cfg, cid)}")
        self.cfg, self.cid, self.ids = cfg, cid, ids
        self.cids = [cid]
        self.total = len(ids)

    def run(self):
        sys.path.insert(0, str(TOOLS))
        from ps3_to_ps4 import add_duet_parts
        lk = _console_lock(self.cid)
        if not lk.acquire(blocking=False):
            self.current = "wartet auf die laufende Übertragung zu dieser PS3 …"
            lk.acquire()
        state = store.load(f"duetfix_{self.cid}", {"fixed": []})
        c = consoles.get(self.cfg, self.cid)
        ftp = consoles.RetryFtp(c, timeout=60)
        ftp.on_wait = lambda t: setattr(self, "current", t)
        try:
            for sid in self.ids:
                if self.cancelled:
                    break
                self.current = str(sid)
                try:
                    changed = []
                    for name in ("melody_4.xml", "melody.xml"):
                        path = f"{EXPORT}/{sid}/{name}"
                        try:
                            raw = ftp.do(lambda f: consoles.retr(f, path))
                        except Exception:  # noqa: BLE001  file missing (older songs have only melody.xml)
                            continue
                        text, enc = _decode(raw)
                        if not _solo_only(text):
                            continue
                        new = add_duet_parts(text).encode(enc, errors="xmlcharrefreplace")
                        consoles.backup(f"{self.cid}-melody", f"{sid}_{name}", raw)
                        ftp.do(lambda f: f.storbinary(f"STOR {path}", io.BytesIO(new)))
                        if ftp.do(lambda f: consoles.retr(f, path)) != new:
                            raise RuntimeError(f"{name}: Zurücklesen stimmt nicht")
                        changed.append(name)
                    self.done.append(f"{sid}: {', '.join(changed) or 'schon aufgeteilt'}")
                    state["fixed"] = sorted(set(state["fixed"]) | {sid})
                except Exception as e:  # noqa: BLE001  next song
                    self.errors.append(f"{sid}: {type(e).__name__}: {e}")
                self.done_bytes += 1
        finally:
            ftp.close()
            lk.release()
            store.save(f"duetfix_{self.cid}", state)
            store.log("ps3-duetfix", f"{c['name']}: Duett-Aufteilung für {len(self.done)} Songs eingetragen"
                      + (f", {len(self.errors)} Fehler" if self.errors else "") + " – SingStar neu starten",
                      console=self.cid, songs=self.ids[:200])

    def state(self) -> dict:
        st = super().state()
        st["unit"] = "Songs"
        return st
