"""MiSTer with the StarCore karaoke core: export UltraStar songs and transfer them by FTP, like PS3/PS4.

Format: karaoke-mister/docs/mister_song_format.md (converter: tools/to_mister.py). The conversion runs on the PC
into the folder "MiSTer-Fassungen" (settings, default build/mister/<song folder>/), which is transferred as it is.
Video profile per console (tools/video_profiles.py): videos of other profiles than the standard are kept in
_profile/<profile>/<song folder>/. What was sent to which console is in the store file mister_<console id>.

Console entry (settings): {id, type "mister", name, host, port 21, user "root", root "/media/fat/games/StarCore",
video_profile "mister" (default), video_peak own peak bitrate in kbit/s or None};
the root password lives in data/secrets.json ("mister": {console id: password}), never in the repository.

Transfer per song: upload changed files into <root>/../.stardex-tmp/<folder> (outside the library, same file system),
move unchanged files over from the old folder, then rename into <root>/<folder>, so the library scan never sees half
a song. The StarCore app reads the library only when it starts: afterwards /media/fat/Scripts/starcore.sh is run over
SSH (FTP cannot run commands) with the same root password, via Windows' ssh.exe and SSH_ASKPASS. A key cannot be
installed: the MiSTer's root file system (/root/.ssh) is read-only.
"""
import calendar
import concurrent.futures
import ftplib
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import consoles
import library
import store
import to_mister  # tools/, on sys.path via library
import video_profiles  # tools/

DEFAULT_PORT = 21
DEFAULT_ROOT = "/media/fat/games/StarCore"
OLD_ROOT = "/media/fat/karaoke/songs"  # until StarCore's release layout (2026-12-05); gone on the MiSTer
DEFAULT_DIR = str(library.ROOT / "build" / "mister")
STARCORE = "/media/fat/Scripts/starcore.sh"
APP = "/media/fat/StarCore/starcore"
KNOWN_HOSTS = store.DATA / "mister_known_hosts"
NORMALIZE_LUFS = -14.0
SOURCE_NAMES = {"ps3disc": "PS3-Disc", "ps3lib": "PS3-Bibliothek", "ps4pkg": "PS4-Paket (übernommen)",
                "pkg": "PS4-Paket", "ps3ver": "PS3-Fassung"}


# ---------------------------------------------------------------- settings
def settings() -> dict:
    s = store.load("settings", {})
    import versions
    v = versions.get(s)["mister"]
    return {"dir": str(library.local_config.storage(s)["mister_dir"]), "normalize": v["loudness"] is not None,
            "loudness": v["loudness"], "keep": v["keep"]}


def password(cid: str) -> str:
    return (store.load("secrets", {}).get("mister") or {}).get(cid, "")


def set_password(cid: str, pw: str):
    sec = store.load("secrets", {})
    sec.setdefault("mister", {})[cid] = pw
    store.save("secrets", sec)


def root(c: dict) -> str:
    """Song folder on the MiSTer. Settings saved with the old default mean the new one: StarCore no longer looks there,
    and an export would create the folder again."""
    r = (c.get("root") or DEFAULT_ROOT).strip().rstrip("/")
    return DEFAULT_ROOT if r == OLD_ROOT else r


def tmp_base(c: dict) -> str:
    return posixpath.dirname(root(c)) + "/.stardex-tmp"


# ---------------------------------------------------------------- songs
extract_pkg = None  # app: callback(song) -> folder with melody_1.xml + video.mp4 unpacked from our PS4 package


def source(s: dict) -> dict | None:
    """Where the MiSTer version of a library song comes from (cheap, no file access for the library list):
    {"kind": "ultrastar", "folder", "txt"} - the UltraStar folder as it is, or
    {"kind": "singstar", "via", "dir"} - a SingStar song folder (melody*.xml + video.mp4, sound inside the video)
    converted to UltraStar first (tools/ss_to_us.py). None: nothing usable (PS2 song without a PS4 package).
    The song's master source wins if the MiSTer can use it (manager/sources.py)."""
    import sources
    return sources.mister(s)


def folder_name(s: dict) -> str | None:
    src = source(s)
    if not src:
        return None
    if src["kind"] == "ultrastar":
        return to_mister.safe_name(Path(src["folder"]).name)
    # SingStar songs: "Artist - Title", with the song id if the library has another song of that name
    return to_mister.safe_name(f"{s['artist']} - {s['title']}" + (f" ({s['id']})" if s.get("namesakes") else ""))


def melody_file(d: Path) -> Path | None:
    """PS4 melody_1.xml, PS3 melody_4.xml / melody.xml (highest version)."""
    files = sorted(d.glob("melody*.xml"), key=lambda p: int(re.search(r"_(\d+)", p.name).group(1))
                   if re.search(r"_(\d+)", p.name) else 0)
    return files[-1] if files else None


_vocab: set[str] | None = None
_vocab_lock = threading.Lock()


def vocabulary(songs: dict | None = None) -> set[str]:
    """Known words for word ends after held notes (ss_to_us): UltraStar texts of the library plus the certain words
    of all SingStar melodies on the PC. Built once (~1 min), cached in data/ss_vocab.json."""
    global _vocab
    import json
    import ss_to_us
    with _vocab_lock:
        if _vocab is not None:
            return _vocab
        cache = store.DATA / "ss_vocab.json"
        if cache.exists() and time.time() - cache.stat().st_mtime < 7 * 86400:
            _vocab = set(json.loads(cache.read_text("utf-8")))
            return _vocab
        words: set[str] = set()
        for x in (songs or {}).values():
            src = x.get("sources", {})
            try:
                if src.get("ultrastar", {}).get("txt"):
                    words |= ss_to_us.us_words(library.read_text(Path(src["ultrastar"]["txt"])))
                for k in ("ps3disc", "ps3lib"):
                    if src.get(k, {}).get("id", 0) >= 60000:
                        continue  # own Toolbox songs: broken word separation ("love -", "you") would add fake words
                    d = src.get(k, {}).get("dir")
                    m = melody_file(Path(d)) if d else None
                    if m:
                        words |= ss_to_us.words(ss_to_us.read_melody(m))
            except OSError:
                pass
        _vocab = words
        if songs:
            store.DATA.mkdir(exist_ok=True)
            cache.write_text(json.dumps(sorted(words), ensure_ascii=False), "utf-8")
        return _vocab


def singstar_folder(s: dict, src: dict, songs: dict | None = None) -> tuple[Path, Path, Path]:
    """Write the UltraStar .txt for a SingStar song (only if it changed, so its time stays) and return
    (folder with the .txt, the .txt, folder with video.mp4)."""
    import ss_to_us
    media = Path(src["dir"]) if src["dir"] else None
    if src["via"] == "pkg":
        if not extract_pkg:
            raise to_mister.SongError("PS4-Paket kann hier nicht entpackt werden")
        media = extract_pkg(s)
    if not media or not (media / "video.mp4").exists():
        raise to_mister.SongError(f"video.mp4 fehlt ({src['via']}: {media})")
    mel = melody_file(media)
    if not mel:
        raise to_mister.SongError(f"keine melody*.xml in {media}")
    meta = s.get("meta", {})
    text = ss_to_us.convert(ss_to_us.read_melody(mel), s["artist"], s["title"],
                            extra={"YEAR": meta.get("year"), "GENRE": meta.get("genre"),
                                   "LANGUAGE": meta.get("language"), "CREATOR": "SingStar (StarDex)"},
                            vocab=vocabulary(songs))
    work = Path(settings()["dir"]) / "_singstar" / str(s["id"])
    work.mkdir(parents=True, exist_ok=True)
    txt = work / f"{folder_name(s)}.txt"
    for old in work.glob("*.txt"):
        if old != txt:
            old.unlink()
    if not txt.exists() or txt.read_text("utf-8") != text:
        txt.write_text(text, "utf-8")
    return work, txt, media


def out_dir(s: dict) -> Path:
    return Path(settings()["dir"]) / folder_name(s)


def profile(c: dict) -> video_profiles.Profile:
    """Video profile of a console; unknown or invalid entries count as the standard."""
    try:
        return video_profiles.get(c.get("video_profile"), c.get("video_peak"))
    except (KeyError, ValueError):
        return video_profiles.get()


def variant_dir(s: dict, p: video_profiles.Profile) -> Path | None:
    return to_mister.variant_dir(Path(settings()["dir"]), p, folder_name(s))


def profile_stale(sent: dict | None, p: video_profiles.Profile) -> str | None:
    """Why the video on the console does not match its profile any more, or None. sent: the song's entry in
    mister_<console>; entries from before the profiles (no "video") are the standard, "" = song without video."""
    was = (sent or {}).get("video", video_profiles.get().settings)
    if not was or was == p.settings:
        return None
    return f"Videoprofil geändert, jetzt „{p.label}“ bis {p.peak} kbit/s"


def profile_preview(c: dict, items: list[dict]) -> dict:
    """What a profile change means for songs on a console: {"total", "convert", "ready"}. items: songs whose video has
    to be replaced. Only looks at files, converts nothing."""
    p = profile(c)

    def ready(s: dict) -> bool:
        out, var = out_dir(s), variant_dir(s, p)
        side = to_mister.read_side(out)
        rels = [k for k in {**side, **(to_mister.read_side(var) if var else {})} if k.endswith(".mister.mpg")]
        src = source(s)
        for rel in rels:
            if src["kind"] == "ultrastar":
                h = to_mister.header(Path(src["txt"])) or {}
                orig = to_mister.resolve(Path(src["folder"]), h.get("VIDEO", ""))
            else:
                orig = Path(src["dir"]) / "video.mp4" if src["dir"] else None
            if orig is None or not orig.is_file():
                return False  # e.g. inside a package: only known when converting
            if to_mister.video_state(orig, out / rel, side, rel, p, var)[0] == "convert":
                return False
        return bool(rels)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        n = sum(ex.map(ready, items))
    return {"total": len(items), "convert": len(items) - n, "ready": n}


_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def song_lock(name: str) -> threading.Lock:
    """Two consoles may get the same song at the same time; its folder on the PC is worked on by one job at a time."""
    with _locks_guard:
        return _locks.setdefault(name, threading.Lock())


# ---------------------------------------------------------------- FTP
def connect(c: dict, timeout: float = 20) -> ftplib.FTP:
    pw = password(c["id"])
    if not pw:
        raise RuntimeError(f"{c['name']}: kein FTP-Passwort gespeichert (Einstellungen → Konsolen)")
    f = ftplib.FTP(encoding="utf-8")
    f.connect(c["host"], c.get("port") or DEFAULT_PORT, timeout=timeout)
    f.login(c.get("user") or "root", pw)
    try:
        f.sendcmd("OPTS UTF8 ON")
    except ftplib.all_errors:
        pass
    f.voidcmd("TYPE I")
    return f


def listing(f: ftplib.FTP, path: str) -> dict[str, dict] | None:
    """{name: MLSD facts} of a folder, None if it does not exist."""
    try:
        return {n: facts for n, facts in f.mlsd(path, ["type", "size", "modify"]) if n not in (".", "..")}
    except ftplib.error_perm:
        return None


def rmtree(f: ftplib.FTP, path: str):
    items = listing(f, path)
    if items is None:
        return
    for n, facts in items.items():
        p = f"{path}/{n}"
        if facts.get("type") == "dir":
            rmtree(f, p)
        else:
            f.delete(p)
    f.rmd(path)


def makedirs(f: ftplib.FTP, path: str):
    cur = ""
    for part in path.strip("/").split("/"):
        cur += "/" + part
        try:
            f.mkd(cur)
        except ftplib.error_perm:
            pass  # exists


def _mtime(modify: str) -> float | None:
    m = re.match(r"(\d{14})", modify or "")
    return calendar.timegm(time.strptime(m.group(1), "%Y%m%d%H%M%S")) if m else None


def scan(cfg: dict, cid: str) -> dict:
    """Song folders on the MiSTer (top level of the library root) and, with SSH, free space."""
    c = consoles.get(cfg, cid)
    old = consoles.load(cid) or {}
    f = connect(c)
    try:
        items = listing(f, root(c))
    finally:
        f.close()
    if items is None:
        raise RuntimeError(f"Ordner {root(c)} fehlt auf dem MiSTer (StarCore installiert?)")
    folders = sorted(n for n, x in items.items() if x.get("type") == "dir" and not n.startswith("."))
    free, ssh_ok = None, False
    if ssh_possible(c):
        r = ssh(c, f"df -k {shlex.quote(root(c))} | tail -1", timeout=15)
        ssh_ok = r.returncode == 0
        m = re.search(r"\s(\d+)\s+\d+%", r.stdout)
        free = int(m.group(1)) * 1024 if m else None
    added, removed = set(folders) - set(old.get("folders", folders)), set(old.get("folders", [])) - set(folders)
    if old and (added or removed):
        store.log("mister-change", f"{c['name']}: {len(added)} Songs hinzugekommen, {len(removed)} entfernt",
                  added=sorted(added)[:200], removed=sorted(removed)[:200], console=cid)
    return consoles.save(cid, {"time": time.time(), "folders": folders, "free": free, "ssh": ssh_ok})


# ---------------------------------------------------------------- SSH (only to restart the app)
def ssh_exe() -> str | None:
    win = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "OpenSSH" / "ssh.exe"
    return str(win) if win.exists() else shutil.which("ssh")


def _askpass() -> Path:
    """Helper ssh.exe runs to get the password (SSH_ASKPASS): prints it from the environment, so the password is
    never written to a file or put on a command line."""
    p = store.DATA / "mister_askpass.cmd"
    body = f'@"{sys.executable}" -c "import os,sys;sys.stdout.write(os.environ[\'STARDEX_ASKPASS\']+chr(10))"\r\n'
    if not p.exists() or p.read_bytes() != body.encode():
        store.DATA.mkdir(exist_ok=True)
        p.write_bytes(body.encode())
    return p


def ssh_possible(c: dict) -> bool:
    return bool(ssh_exe() and password(c["id"]))


def ssh(c: dict, cmd: str, timeout: float = 60) -> subprocess.CompletedProcess:
    """Run a command on the MiSTer with the stored root password (the root file system is read-only, so no key can
    be installed there). Windows' own OpenSSH; the password comes through SSH_ASKPASS."""
    exe, pw = ssh_exe(), password(c["id"])
    if not exe or not pw:
        return subprocess.CompletedProcess([], 255, "", "SSH nicht möglich (ssh.exe oder Passwort fehlt)")
    env = {**os.environ, "SSH_ASKPASS": str(_askpass()), "SSH_ASKPASS_REQUIRE": "force", "DISPLAY": "stardex",
           "STARDEX_ASKPASS": pw}
    args = [exe, "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={KNOWN_HOSTS}",
            "-o", "ConnectTimeout=6", "-o", "PubkeyAuthentication=no", "-o", "NumberOfPasswordPrompts=1",
            "-o", "PreferredAuthentications=password,keyboard-interactive",
            f"{c.get('user') or 'root'}@{c['host']}", cmd]
    try:
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, stdin=subprocess.DEVNULL, env=env)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", f"keine Antwort nach {timeout:.0f} s")


def restart(c: dict, log=None) -> tuple[bool, str]:
    """Run starcore.sh (loads the core, restarts the app; ~2–12 s)."""
    r = ssh(c, STARCORE, timeout=90)
    out = (r.stdout + r.stderr).strip()
    if log:
        log(out or f"starcore.sh: Code {r.returncode}")
    return r.returncode == 0, out


# ---------------------------------------------------------------- jobs
class ExportJob(consoles.Job):
    """Convert UltraStar songs (2 at a time) and transfer each one as soon as it is ready."""

    def __init__(self, cfg: dict, cid: str, items: list[dict], restart: bool = True):
        c = consoles.get(cfg, cid)
        super().__init__(f"{items[0]['artist']} – {items[0]['title']} → {c['name']}" if len(items) == 1
                         else f"{len(items)} Songs → {c['name']}")
        self.cfg, self.cid, self.items, self.do_restart = cfg, cid, items, restart
        self.cids = [cid]
        self.total = len(items)
        self.after = None
        self._status: dict[int, str] = {}
        self.library = None  # app: all library songs (word list for SingStar songs)
        self._lock = threading.Lock()
        self.results: dict[int, dict] = {}

    def _show(self, sid: int, text: str | None):
        with self._lock:
            if text is None:
                self._status.pop(sid, None)
            else:
                self._status[sid] = text
            self.current = " · ".join(self._status.values())

    def _convert(self, s: dict) -> dict:
        name = f"{s['artist']} – {s['title']}"
        st = settings()
        self._show(s["id"], f"{name}: umwandeln")

        def prog(kind, frac):
            self._show(s["id"], f"{name}: {kind} {frac * 100:.0f} %")
        src = source(s)
        if src["kind"] == "ultrastar":
            folder, txt, media = Path(src["folder"]), Path(src["txt"]), None
        else:
            self._show(s["id"], f"{name}: SingStar → UltraStar ({SOURCE_NAMES.get(src['via'], src['via'])})")
            folder, txt, media = singstar_folder(s, src, self.library)
        p = profile(consoles.get(self.cfg, self.cid))
        import sources
        with song_lock(folder_name(s)):
            r = to_mister.convert(folder, out_dir(s), st["loudness"],
                                  log=lambda t: self.log.append(f"{name}: {t}"), progress=prog,
                                  cancelled=lambda: self.cancelled, txt=txt, media=media,
                                  profile=p, variant=variant_dir(s, p))
            sources.write_build(out_dir(s) / "build.json", s, sources.mister_src_key(src, s), "mister")
        self._show(s["id"], f"{name}: wartet auf Übertragung")
        return r

    def run(self):
        c = consoles.get(self.cfg, self.cid)
        state = store.load(f"mister_{self.cid}", {})
        f = None
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            futs = {}
            for s in self.items:
                if source(s):
                    futs[ex.submit(self._convert, s)] = s
                else:
                    self._fail(s, "keine verwendbare Quelle (PS2-Song: erst PS4-Paket bauen)", state)
            for fu in concurrent.futures.as_completed(futs):
                s = futs[fu]
                name = f"{s['artist']} – {s['title']}"
                if self.cancelled:
                    self._show(s["id"], None)
                    continue
                try:
                    r = fu.result()
                    if f is None:
                        f = connect(c, timeout=60)
                    try:
                        self._upload(f, c, s, r["paths"])
                    except (ftplib.error_temp, EOFError, OSError):  # connection lost: once more with a new one
                        try:
                            f.close()
                        except Exception:  # noqa: BLE001
                            pass
                        f = connect(c, timeout=60)
                        self._upload(f, c, s, r["paths"])
                    self.done_bytes += 1
                    self.done.append(name + (" – " + "; ".join(r["warnings"]) if r["warnings"] else ""))
                    self.log.append(f"{name}: übertragen ({', '.join(r['notes']) or 'unverändert'})")
                    for w in r["warnings"]:
                        self.log.append(f"{name}: Hinweis: {w}")
                    state[str(s["id"])] = {"folder": folder_name(s), "time": time.time(), "warnings": r["warnings"],
                                           "video": r["video"]}
                except to_mister.Cancelled:
                    pass
                except Exception as e:  # noqa: BLE001  report and go on with the next song
                    self._fail(s, str(e) if isinstance(e, (to_mister.SongError, RuntimeError))
                               else f"{type(e).__name__}: {e}", state)
                finally:
                    self._show(s["id"], None)
        if f is not None:
            try:
                f.quit()
            except Exception:  # noqa: BLE001
                pass
        store.save(f"mister_{self.cid}", state)
        store.log("mister-export", f"{c['name']}: {len(self.done)} Songs übertragen"
                  + (f", {len(self.errors)} Fehler" if self.errors else ""), console=self.cid,
                  songs=[s["id"] for s in self.items][:500])
        if self.done and not self.cancelled:
            self._finish(c)
        try:
            scan(self.cfg, self.cid)
        except Exception as e:  # noqa: BLE001
            self.log.append(f"Lesen nach der Übertragung fehlgeschlagen: {e}")
        if self.after:
            self.after()

    def _fail(self, s: dict, why: str, state: dict):
        self.done_bytes += 1
        self.errors.append(f"{s['artist']} – {s['title']}: {why}")
        self.log.append(f"FEHLER {s['artist']} – {s['title']}: {why}")
        was = state.get(str(s["id"]), {})
        state[str(s["id"])] = {"folder": folder_name(s), "time": time.time(), "error": why,
                               **({"video": was["video"]} if "video" in was else {})}  # still the old one there

    def _upload(self, f: ftplib.FTP, c: dict, s: dict, files: dict[str, Path]):
        """files: {path inside the song folder on the console: local file}."""
        name, local = folder_name(s), out_dir(s)
        label = f"{s['artist']} – {s['title']}"
        dst, tmp = f"{root(c)}/{name}", f"{tmp_base(c)}/{name}"
        old = tmp + ".old"
        makedirs(f, root(c))
        makedirs(f, tmp_base(c))
        rmtree(f, tmp)
        rmtree(f, old)
        have = listing(f, dst)
        f.mkd(tmp)
        total = sum(p.stat().st_size for p in files.values())
        sent, reuse = 0, []
        for rel, p in files.items():
            st = p.stat()
            e = (have or {}).get(rel)
            rt = _mtime(e.get("modify", "")) if e else None
            if e and e.get("type") == "file" and int(e.get("size", -1)) == st.st_size \
                    and (rt is None or abs(rt - st.st_mtime) <= 2):
                reuse.append(rel)
                total -= st.st_size
                continue
            if "/" in rel:
                makedirs(f, posixpath.dirname(f"{tmp}/{rel}"))

            def cb(b, _p=[0]):
                _p[0] += len(b)
                self._show(s["id"], f"{label}: Upload {(sent + _p[0]) / 2**20:.0f}/{total / 2**20:.0f} MB")
                if self.cancelled:
                    raise RuntimeError("abgebrochen")
            with open(p, "rb") as fh:
                f.storbinary(f"STOR {tmp}/{rel}", fh, blocksize=1 << 20, callback=cb)
            sent += st.st_size
            try:  # remote time = local time, so the next export recognises the file as unchanged
                f.sendcmd(f"MFMT {time.strftime('%Y%m%d%H%M%S', time.gmtime(st.st_mtime))} {tmp}/{rel}")
            except ftplib.all_errors:
                pass
        if have is not None:
            f.rename(dst, old)
            try:
                for rel in reuse:
                    f.rename(f"{old}/{rel}", f"{tmp}/{rel}")
            except ftplib.all_errors:
                f.rename(old, dst)  # put the old song back, the new one stays in the temp folder
                raise
        f.rename(tmp, dst)
        if have is not None:
            rmtree(f, old)
        if not settings()["keep"]:  # Fassungen: MiSTer version not kept on the PC, built again when needed
            shutil.rmtree(local, ignore_errors=True)
            if var := variant_dir(s, profile(c)):
                shutil.rmtree(var, ignore_errors=True)

    def _finish(self, c: dict):
        if not self.do_restart:
            self.log.append("Neustart abgewählt – StarCore neu starten, damit die neuen Songs erscheinen.")
            return
        if not ssh_possible(c):
            self.log.append("Neustart per SSH nicht möglich (ssh.exe fehlt) – "
                            "StarCore von Hand neu starten, damit die neuen Songs erscheinen.")
            self.note = "StarCore neu starten, damit die neuen Songs erscheinen"
            return
        self.current = "StarCore neu starten"
        ok, out = restart(c, self.log.append)
        if not ok:
            self.errors.append(f"Neustart fehlgeschlagen: {out[-300:]}")
            return
        self.current = "Bibliothek auf dem MiSTer prüfen"
        r = ssh(c, f"{APP} --scan {shlex.quote(root(c))}", timeout=120)
        lines = [x for x in r.stdout.splitlines() if x.strip()]
        if r.returncode or not lines:
            self.errors.append(f"Prüfung mit starcore --scan nicht möglich: {(r.stderr.strip() or r.returncode)}")
            return
        bad = [x for x in lines if x.startswith(("NOA", "ERR")) or "[video:" in x]
        self.log.append("== starcore --scan")
        self.log.extend(lines[-60:] if len(lines) > 60 else lines)
        if bad:
            self.errors.append(f"MiSTer meldet {len(bad)} Songs mit Problemen: " + " | ".join(b.strip() for b in bad[:10]))

    def state(self) -> dict:
        st = super().state()
        st["unit"] = "Songs"
        st["note"] = getattr(self, "note", None)
        return st


class RemoveJob(consoles.Job):
    def __init__(self, cfg: dict, cid: str, items: list[dict], restart: bool = True):
        c = consoles.get(cfg, cid)
        super().__init__(f"{len(items)} Songs von {c['name']} entfernen")
        self.cfg, self.cid, self.items, self.do_restart = cfg, cid, items, restart
        self.cids = [cid]
        self.total = len(items)
        self.after = None

    def run(self):
        c = consoles.get(self.cfg, self.cid)
        have = set((consoles.load(self.cid) or {}).get("folders", []))
        state = store.load(f"mister_{self.cid}", {})
        f = connect(c, timeout=60)
        try:
            for s in self.items:
                n = folder_name(s)
                self.done_bytes += 1
                if not n or n not in have:
                    continue
                self.current = n
                rmtree(f, f"{root(c)}/{n}")
                state.pop(str(s["id"]), None)
                self.done.append(n)
        finally:
            f.close()
        store.save(f"mister_{self.cid}", state)
        store.log("mister-remove", f"{c['name']}: {len(self.done)} Songs entfernt", files=self.done, console=self.cid)
        if self.done and self.do_restart and ssh_possible(c):
            self.current = "StarCore neu starten"
            ok, out = restart(c, self.log.append)
            if not ok:
                self.errors.append(f"Neustart fehlgeschlagen: {out[-300:]}")
        scan(self.cfg, self.cid)
        if self.after:
            self.after()
