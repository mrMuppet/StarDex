"""Abgleich-Motor: "say what should be on a device – StarDex does the rest" (docs/ABGLEICH.md).

One state per song and device (STATES), computed from the tick (selection "want"), what the device has (its scan)
and whether that copy is current (fingerprints, see below). One runner per device works through todo / update /
remove whenever it can, with the existing transfer jobs as drivers. What only the user can do (install a PS4
package, close SingStar, start a PS3 transfer) is a waiting state of the runner, not a dialog.

Is the device's copy current?
  PS4  the scan reads the size of every installed ac.pkg; ≠ the package on the PC -> outdated (ps4_outdated)
  PS3  fingerprint (store device_<id>: {song id: {"fp": {name: size}, "time"}}) of the files sent, recorded after
       each verified upload (ps3write); ≠ the kept PS3 version on the PC -> outdated. Songs sent before
       fingerprints existed: sync.ps3_outdated (built after the last transfer).
  MiSTer what was sent with which video profile (mister_<id>, mister.profile_stale)
"""
import json
import os
import socket
import subprocess
import threading
import time
from pathlib import Path

import consoles
import library
import store

STATES = ("ok", "update", "todo", "remove", "cannot", "off")
WAIT_TODO = {"pending": "liegt in /data/pkg – auf der PS4 im GoldHEN-Paket-Installer installieren",
             "queued": "fürs Disc-Pack vorgemerkt"}
TITLE = "CUSA00033"
PS4CTL = library.ROOT / "tools" / "dev" / "remote" / "ps4ctl.bat"  # optional remote control (dev setup only)


# ---------------------------------------------------------------- state per song and device
def state(cell: dict, want: bool) -> str:
    """The one state shown, from sync.cell(...) ({have, can, keep, why}) and the tick."""
    have = cell.get("have")
    if not want:
        return "remove" if have in ("have", "wait") else "off"
    keep = cell.get("keep")
    if keep == "ok":
        return "ok"
    if keep == "stale":
        return "update"
    if keep == "na":
        return "cannot"
    return "todo"  # missing, wait (on its way), problem (last transfer failed, tried again)


def counts(rows: list[dict], cid: str) -> dict:
    out = {k: 0 for k in STATES}
    for r in rows:
        c = (r.get("cells") or {}).get(cid)
        if c:
            out[c["s"]] += 1
    return out


# ---------------------------------------------------------------- fingerprints
def fingerprints(cid: str) -> dict:
    return store.load(f"device_{cid}", {})


def record(cid: str, sid: int, fp: dict):
    d = fingerprints(cid)
    d[str(sid)] = {"fp": fp, "time": time.time()}
    store.save(f"device_{cid}", d)


def forget(cid: str, sids):
    d = fingerprints(cid)
    for sid in sids:
        d.pop(str(sid), None)
    store.save(f"device_{cid}", d)


def pc_fp_ps4(s: dict) -> dict | None:
    p = s.get("pkg")
    if not p:
        return None

    def read():
        try:
            return {"pkg": os.path.getsize(p["file"])}
        except OSError:
            return None
    return cached(("pkg", p["file"]), read)


PS3_FILES = ("video.mp4", "preview.mp4", "melody.xml")


_cache: dict = {}  # file facts of the PC versions, read once per library build (the library may be on a network drive)


def clear_cache():
    """Called whenever the app reads the PC library again (a version was built, changed …)."""
    _cache.clear()


def cached(key, fn):
    if key not in _cache:
        _cache[key] = fn()
    return _cache[key]


def pc_fp_ps3(d: Path | None, fresh: bool = False) -> dict | None:
    """Sizes of a built PS3 version (ps3versions.stored). fresh: read now (after an upload), not from the cache."""
    if not d:
        return None

    def read():
        try:
            return {n: (d / n).stat().st_size for n in PS3_FILES}
        except OSError:
            return None
    return read() if fresh else cached(("ps3fp", str(d)), read)


def outdated(fp_dev: dict | None, fp_pc: dict | None, what: str) -> str | None:
    if not fp_dev or not fp_pc or fp_dev.get("fp") == fp_pc:
        return None
    return f"auf {what} eine ältere Fassung als am PC"


def ps4_outdated(remote_size: int | None, s: dict, name: str) -> str | None:
    """PS4: the installed ac.pkg (size from the scan) is not the package on the PC. Only for StarDex's own labels
    (130…): an official package of another make must never count as an old version of ours."""
    pc = pc_fp_ps4(s)
    if remote_size is None or not pc or not (s.get("label") or "").startswith("130") or remote_size == pc["pkg"]:
        return None
    return f"auf der {name} eine andere Fassung als am PC – wird ersetzt (SingStar muss dafür beendet sein)"


# ---------------------------------------------------------------- PS4 remote state
def ps4_running(host: str, timeout: float = 2.0) -> str | None | bool:
    """Title id running on the PS4 (device discovery, as ps4ctl status); "" = none, False = no answer."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.bind(("", 0))
        s.sendto(b"SRCH * HTTP/1.1\ndevice-discovery-protocol-version:00020020\n", (host, 987))
        data, _ = s.recvfrom(2048)
    except OSError:
        return False
    finally:
        s.close()
    for ln in data.decode("utf-8", "replace").splitlines()[1:]:
        if ln.startswith("running-app-titleid:"):
            return ln.split(":", 1)[1].strip().strip("\x00")
    return ""


def can_close_singstar() -> bool:
    return PS4CTL.exists()


def close_singstar() -> tuple[bool, str]:
    if not PS4CTL.exists():
        return False, "Fernsteuerung nicht eingerichtet – SingStar bitte auf der PS4 beenden"
    p = subprocess.run([str(PS4CTL), "close"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=90, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return p.returncode == 0, (p.stdout + p.stderr).strip()


# ---------------------------------------------------------------- runner per device
BACKOFF = [300, 900, 3600]


class Runner:
    """Works through one device's todo / update / remove. ctx: the app (see app.EngineCtx): rows(cid),
    run(cid, rows, runner) -> wait (None: done, else {"kind", "text"}), online(cid), busy(cid), name(cid)."""
    all: dict[str, "Runner"] = {}

    def __init__(self, ctx, cid: str):
        self.ctx, self.cid = ctx, cid
        self.wake = threading.Event()
        self.started = False  # manual devices: the user pressed "Starten" for the current batch
        self._paused = bool(store.load("engine", {}).get(cid, {}).get("paused", False))
        self.status = {"kind": "idle", "text": ""}
        self.errors, self.fails, self.retry_at = [], 0, 0.0
        self.job = None  # id of the transfer job running now
        self.last_done = None
        self.tries = {}
        threading.Thread(target=self._loop, daemon=True).start()

    @classmethod
    def get(cls, ctx, cid: str) -> "Runner":
        if cid not in cls.all:
            cls.all[cid] = Runner(ctx, cid)
        return cls.all[cid]

    @classmethod
    def kick_all(cls):
        for r in cls.all.values():
            r.kick()

    def kick(self):
        self.wake.set()

    @property
    def paused(self) -> bool:
        return self._paused

    @paused.setter
    def paused(self, on: bool):
        """Kept across restarts (store "engine")."""
        self._paused = bool(on)
        d = store.load("engine", {})
        d.setdefault(self.cid, {})["paused"] = self._paused
        store.save("engine", d)

    def mode(self) -> str:
        return self.ctx.mode(self.cid)

    def _set(self, kind: str, text: str = "", **kw):
        self.status = {"kind": kind, "text": text, **kw}

    def _loop(self):
        time.sleep(3)  # let the app come up
        while True:
            try:
                self.step()
            except Exception as e:  # noqa: BLE001
                self._fail(f"{type(e).__name__}: {e}")
            self.wake.wait(20)
            self.wake.clear()

    def _fail(self, text: str):
        self.errors = (self.errors + [f"{time.strftime('%d.%m. %H:%M')} {text}"])[-20:]
        self.retry_at = time.time() + BACKOFF[min(self.fails, len(BACKOFF) - 1)]
        self.fails += 1
        self._set("error", text, retry_at=self.retry_at)
        store.log("engine", f"{self.ctx.name(self.cid)}: {text}", console=self.cid)

    def step(self):
        cid = self.cid
        if self.paused:
            return self._set("paused", "angehalten")
        if not self.ctx.online(cid):
            return self._set("offline", "nicht erreichbar – geht weiter, sobald es online ist")
        if self.ctx.busy(cid):
            return self._set("busy", "ein anderer Auftrag läuft für dieses Gerät")
        rows = self.ctx.rows(cid)
        n = counts(rows, cid)
        todo = n["todo"] + n["update"] + n["remove"]
        if not todo:
            self.started, self.fails = False, 0
            return self._set("done", "aktuell")
        if self.status.get("kind") == "error" and time.time() < self.retry_at:
            return
        if self.mode() == "manual" and not self.started:
            return self._set("manual", f"{todo} Änderungen warten – „Starten“ drücken, wenn gerade niemand singt")
        wait = self.ctx.run(cid, rows, self)
        self.job = None
        if wait:
            self.fails = 0
            return self._set(wait["kind"], wait["text"], **{k: v for k, v in wait.items() if k not in ("kind", "text")})
        self.fails, self.last_done = 0, time.time()
        self._set("idle", "")
        self.kick()  # look again right away: the next batch, or "aktuell"

    def guard(self, step: str, ids):
        """The same step for the same songs a third time in a row did not help: stop (error, retried later)
        instead of transferring the same thing every 20 seconds."""
        key = (step, tuple(sorted(map(str, ids))))
        self.tries[key] = self.tries.get(key, 0) + 1
        if len(self.tries) > 50:
            self.tries = {key: self.tries[key]}
        if self.tries[key] > 2:
            self.tries.pop(key)
            raise RuntimeError(f"„{step}“ hat zweimal nichts geändert – bitte die Gründe beim Song ansehen")

    def wait_job(self, job) -> list[str]:
        """Start a transfer job (shown in the jobs list) and wait for it; returns its errors."""
        self.job = job.id
        job.start()
        while not job.finished:
            self._set("running", job.title, job=job.id)
            time.sleep(1)
        return list(job.errors)

    def state(self) -> dict:
        return {"id": self.cid, "mode": self.mode(), "paused": self.paused, "started": self.started,
                "status": self.status, "errors": self.errors[-5:], "job": self.job}


def settings_mode(c: dict) -> str:
    """auto: transfer whenever reachable; manual: only after "Starten" (default PS3: FTP disturbs singing)."""
    return c.get("transfer") or ("manual" if c["type"] == "ps3" else "auto")


def json_safe(o):
    return json.loads(json.dumps(o, default=str))
