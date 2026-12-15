"""The library folder (tools/local_config.storage):

  <root>/quellen/{ultrastar, eingang, ps3-bibliothek, ps3-discs, ps2-discs, von-konsolen}   originals, only read
  <root>/fassungen/{ps4/<source>, ps3, mister}                                      built from them
  <root>/stardex/                                    the library's own data (settings, song ids, decisions …)

This installation only keeps a pointer to it, so a new installation opens an existing library with one click.
A source can stay in another folder ("external", settings paths.external).

Old setups with single folders (no library yet) get it once: open_library() creates the folder, takes over the
data from manager/data, keeps the old source folders as external sources (nothing is moved) and moves only the
built versions (PS4 packages, PS3/MiSTer versions) into fassungen/ with a MoveVersionsJob.
"""
import os
import shutil
from pathlib import Path

import consoles
import library
import store

lc = library.local_config
LABEL = {"ultrastar_dir": "UltraStar-Songs", "ultrastar_inbox": "Eingang für neue UltraStar-Songs", "ps3_export_dir": "PS3-Bibliothek (Toolbox-Export)",
         "ps3_imports": "Eingelesene PS3-Discs", "ps2_root": "PS2-Discs", "console_imports": "Von Konsolen übernommen",
         "pkg_root": "PS4-Pakete", "ps3_dir": "PS3-Fassungen", "mister_dir": "MiSTer-Fassungen"}
PKG_KEEP = ("pkgs", "pkgs_old", "report.json", "report.md", "logs")  # work/ is scratch, stays behind
# manager/data files that belong to this installation, not to the library
LOCAL_FILES = {"settings.json", "secrets.json", "ps2_index.json", "duet_cache.json", "ss_vocab.json",
               "mister_known_hosts", "mister_askpass.cmd"}
OLD_DATA = store.DATA / "vor-bibliothek"  # originals after they were taken over (kept as a backup)


def _count(key: str, p: Path) -> str:
    """Short content note for the settings ("230 Songs", "1126 Pakete", "fehlt")."""
    if not p or not p.is_dir():
        return "fehlt"
    try:
        if key == "pkg_root":
            n = sum(len(list((p / sub / "pkgs").glob("*.pkg"))) for sub in lc.PKG_SUBDIRS.values())
            return f"{n} Pakete"
        if key == "ps3_export_dir":
            return f"{len([d for d in p.iterdir() if d.is_dir() and d.name.isdigit()])} Songs"
        n = len([d for d in p.iterdir() if d.is_dir() and not d.name.startswith("_")])
        return f"{n} {'Discs' if key in ('ps3_imports', 'ps2_root') else 'Ordner' if key == 'console_imports' else 'Songs'}"
    except OSError as e:
        return f"nicht lesbar ({e.strerror})"


def current() -> dict:
    """For the settings: library folder, where every folder is, what is in it."""
    st = lc.storage()
    return {"root": str(st["root"]) if st["root"] else None,
            "external": {k: str(v) for k, v in st["external"].items()},
            "folders": [{"key": k, "label": LABEL[k], "path": str(st[k]) if st.get(k) else "",
                         "source": k in lc.SOURCE_KEYS, "external": k in st["external"],
                         "content": _count(k, st.get(k))} for k in lc.LAYOUT]}


def _abs_root(root: str) -> Path:
    root = Path((root or "").strip().strip('"'))
    if not root.is_absolute():
        raise ValueError("Bitte einen vollständigen Pfad angeben, z. B. D:\\StarDex")
    return root


def _make_layout(root: Path, external: dict):
    for k, rel in lc.LAYOUT.items():
        if k not in external:
            (root / rel).mkdir(parents=True, exist_ok=True)
    (root / "stardex").mkdir(parents=True, exist_ok=True)


def take_over_data(lib: Path, archive: bool = True):
    """Copy the library data of manager/data (+ song_ids.json, build/ps2_choice.json) into <library>/stardex once
    (never over data the library has already). archive: then move the originals to manager/data/vor-bibliothek/,
    so nothing reads the old copies by mistake (not while the old folders are still in use)."""
    moved = []
    files = [f for f in store.DATA.iterdir() if f.name not in LOCAL_FILES and f.name != OLD_DATA.name
             and not (f.name.startswith("build_") and f.suffix == ".txt") and not f.name.endswith(".tmp")] \
        if store.DATA.is_dir() else []
    files += [p for p in (lc.ROOT / lc.DATA_FILES["song_ids"], lc.ROOT / lc.DATA_FILES["ps2_choice"]) if p.exists()]
    for f in files:
        dst = lib / f.name
        if not dst.exists():  # the library already has it: never overwrite library data
            if f.is_dir():
                shutil.copytree(f, dst)
            else:
                shutil.copy2(f, dst)
        moved.append(f)
    if not archive:
        return [f.name for f in moved]
    OLD_DATA.mkdir(parents=True, exist_ok=True)
    for f in moved:
        shutil.move(str(f), str(OLD_DATA / f.name))
    return [f.name for f in moved]


def adopt_on_start():
    """Library folder set, but its stardex/ has no data yet (library made before the data moved there):
    take over manager/data once. Called before the app reads anything."""
    lib = lc.library_dir()
    if lib and not (lib / "settings.json").exists():
        lib.mkdir(parents=True, exist_ok=True)
        old = store.DATA / "settings.json"
        st = lc._read(old)
        names = take_over_data(lib)
        root = st["paths"]["library_root"]
        st["paths"] = {k: v for k, v in st["paths"].items() if k == "external"}
        store._write(lib / "settings.json", st)
        store._write(old, {"paths": {"library_root": root}})
        store.log("library", f"Bibliotheksdaten nach {lib} übernommen: {', '.join(names) or 'keine'}")


def open_library(root: str, create: bool = False) -> dict:
    """Use the library in root. Existing (root/stardex there): just point to it. New: only with create=True; an old
    single-folder setup brings its data, sources (as external) and built versions along.
    -> {"opened" | "created", "job": MoveVersionsJob or None} or {"need_create": {...}} (nothing done yet)."""
    root = _abs_root(root)
    if (root / "stardex" / "settings.json").exists():
        store._write(store.DATA / "settings.json", {"paths": {"library_root": str(root)}})
        store.log("library", f"Bibliothek {root} geöffnet")
        return {"opened": str(root)}
    cur = lc.storage()
    legacy = cur["root"] is None
    external = {}
    if legacy:  # old single folders: keep them as external sources, nothing is moved
        for k in lc.SOURCE_KEYS:
            p = cur.get(k)
            if p and p.is_dir() and any(p.iterdir()) and p.resolve() != (root / lc.LAYOUT[k]).resolve():
                external[k] = str(p)
    moves = _version_moves(cur, root) if legacy else []
    if not create:
        return {"need_create": {"root": str(root), "legacy": legacy, "external": external,
                                "labels": {k: LABEL[k] for k in external},
                                "moves": [{"label": m["label"], "src": m["src"], "bytes": m["bytes"]} for m in moves],
                                "bytes": sum(m["bytes"] for m in moves)}}
    if busy():
        raise ValueError("Erst die laufenden Aufträge abwarten (Bauen, Übertragen …)")
    _make_layout(root, external)
    lib = root / "stardex"
    st = store.load("settings", {})
    if legacy:
        take_over_data(lib, archive=not moves)  # with versions to move: StarDex stays on the old setup until done
        for k in ("ps3_dir", "mister_dir"):
            st.pop(k, None)
    else:  # second library: same consoles and preferences, but its own songs
        st = {k: v for k, v in st.items() if k != "paths"}
    st["paths"] = {"external": external}
    store._write(lib / "settings.json", st)
    job = None
    if moves:  # built versions: their place is fixed, so they move (until then they stay usable at the old place)
        job = MoveVersionsJob(str(root), moves)
    else:
        store._write(store.DATA / "settings.json", {"paths": {"library_root": str(root)}})
    store.log("library", f"Bibliothek {root} angelegt" + (f" (Quellen bleiben extern: {', '.join(LABEL[k] for k in external)})"
                                                          if external else ""))
    return {"created": str(root), "job": job}


def _version_moves(cur: dict, root: Path) -> list[dict]:
    moves = []

    def add(label, src: Path, dst: Path):
        if src.exists() and src.resolve() != dst.resolve():
            same = src.drive.lower() == dst.drive.lower()
            n = 0 if same else sum(f.stat().st_size for f in ([src] if src.is_file() else src.rglob("*")) if f.is_file())
            moves.append({"label": label, "src": str(src), "dst": str(dst), "how": "rename" if same else "copy", "bytes": n})
    for src_key, sub in cur["pkg_subdirs"].items():
        for item in PKG_KEEP:
            add(f"PS4-Pakete: {sub}/{item}", cur["pkg_root"] / sub / item,
                root / lc.LAYOUT["pkg_root"] / lc.PKG_SUBDIRS[src_key] / item)
    for k in ("ps3_dir", "mister_dir"):
        add(LABEL[k], cur[k], root / lc.LAYOUT[k])
    return moves


def busy() -> bool:
    return any(not j.finished and not isinstance(j, MoveVersionsJob) for j in consoles.Job.all.values())


class MoveVersionsJob(consoles.Job):
    """Old setup -> library: move the built versions into fassungen/. The pointer to the new library is written only
    when everything arrived; cancelled or failed, StarDex stays on the old folders and opening again moves the rest."""

    def __init__(self, root: str, moves: list[dict]):
        super().__init__(f"Fertige Fassungen nach {root} übernehmen")
        self.root, self.todo = root, moves
        self.total = sum(m["bytes"] for m in moves) or 1
        self.after = None

    def _move_tree(self, src: Path, dst: Path):
        files = [src] if src.is_file() else [f for f in src.rglob("*") if f.is_file()]
        for f in files:
            if self.cancelled:
                return
            t = dst if src.is_file() else dst / f.relative_to(src)
            t.parent.mkdir(parents=True, exist_ok=True)
            self.current = f.name
            size = f.stat().st_size
            if t.exists():
                t.unlink()
            shutil.move(str(f), str(t))
            self.done_bytes += size
        if src.is_dir() and not self.cancelled and not any(f.is_file() for f in src.rglob("*")):
            shutil.rmtree(src, ignore_errors=True)  # only empty folders left

    def run(self):
        for m in self.todo:
            if self.cancelled:
                break
            src, dst = Path(m["src"]), Path(m["dst"])
            self.log.append(f"{m['label']}: {src} → {dst}")
            try:
                if m["how"] == "rename" and (not dst.exists() or (dst.is_dir() and not any(dst.iterdir()))):
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if dst.exists():
                        dst.rmdir()
                    os.rename(src, dst)
                else:
                    self._move_tree(src, dst)
                self.done.append(m["label"])
            except OSError as e:
                self.errors.append(f"{m['label']}: {e}")
                break
        if self.cancelled or self.errors:
            self.log.append("Nicht fertig – StarDex bleibt bei den bisherigen Ordnern. Erneut öffnen übernimmt den Rest.")
        else:
            take_over_data(Path(self.root) / "stardex")  # archive the old copies now
            store._write(store.DATA / "settings.json", {"paths": {"library_root": self.root}})
            store.log("library", f"Fertige Fassungen nach {self.root} übernommen – Bibliothek ist aktiv")
        if self.after:
            self.after()
