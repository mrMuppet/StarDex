"""Settings of this setup (console IPs, folders), read from manager/config.json (kept out of the repository).

Copy manager/config.example.json to manager/config.json and fill it in.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "manager" / "config.json"
_UNSET = object()


def _cfg():
    try:
        return json.loads(CONFIG.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def host(console):
    """IP of "ps4" or "ps3"; a placeholder if it is missing."""
    return (_cfg().get(console) or {}).get("host") or f"{console.upper()}-IP-fehlt-in-manager-config.json"


# ---------------------------------------------------------------- storage folders
# With a library folder (settings "paths": {"library_root": ...}) every folder has a fixed place below it:
#   quellen/   originals, only read (eingang/: new UltraStar songs waiting to be taken over, manager/inbox.py) (an external folder can be kept per source: "paths": {"external": {key: dir}})
#   fassungen/ what StarDex builds from them; can be deleted and built again
# Without one, the single folders of config.json / settings "paths" apply as before (old setups).
SETTINGS = ROOT / "manager" / "data" / "settings.json"
SOURCE_KEYS = ("ultrastar_dir", "ultrastar_inbox", "ps3_export_dir", "ps3_imports", "ps2_root", "console_imports")
VERSION_KEYS = ("pkg_root", "ps3_dir", "mister_dir")
LAYOUT = {"ultrastar_dir": "quellen/ultrastar", "ultrastar_inbox": "quellen/eingang", "ps3_export_dir": "quellen/ps3-bibliothek",
          "ps3_imports": "quellen/ps3-discs", "ps2_root": "quellen/ps2-discs", "console_imports": "quellen/von-konsolen",
          "pkg_root": "fassungen/ps4", "ps3_dir": "fassungen/ps3", "mister_dir": "fassungen/mister"}
PKG_SUBDIRS = {"ultrastar": "ultrastar", "ps3disc": "ps3disc", "ps3lib": "ps3lib", "ps2": "ps2"}  # below pkg_root
PKG_SUBDIRS_OLD = {"ultrastar": "batch", "ps3disc": "batch_ps3disc", "ps3lib": "batch_ps3", "ps2": "batch_ps2"}
LEGACY_DEFAULT = {"pkg_root": "build", "ps3_dir": "build/ps3", "mister_dir": "build/mister"}


def _read(p: Path) -> dict:
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def local_settings() -> dict:
    """manager/data/settings.json of this installation: with a library only {"paths": {"library_root": ...}}."""
    return _read(SETTINGS)


def library_dir(local: dict | None = None) -> Path | None:
    """<library folder>/stardex: the library's own data (settings, song ids, decisions, wishlist, history …), so a
    new installation only needs the library folder. None without a library folder (old setups: manager/data)."""
    root = ((local_settings() if local is None else local).get("paths") or {}).get("library_root")
    return _abs(root) / "stardex" if root else None


def _settings():
    """Settings: the library's stardex/settings.json + the pointer to the library from this installation."""
    local = local_settings()
    lib = library_dir(local)
    if not lib:
        return local
    st = _read(lib / "settings.json")
    st["paths"] = {**(st.get("paths") or {}), "library_root": local["paths"]["library_root"]}
    return st


DATA_FILES = {"song_ids": "song_ids.json", "ps2_choice": "build/ps2_choice.json"}  # old place, below the project


def data_file(key: str) -> Path:
    """song_ids.json / ps2_choice.json: in <library>/stardex/, without a library where they always were."""
    lib = library_dir()
    return lib / Path(DATA_FILES[key]).name if lib else ROOT / DATA_FILES[key]


def _abs(v) -> Path:
    return Path(v) if Path(v).is_absolute() else ROOT / v


def legacy_storage(st: dict | None = None) -> dict:
    """The single folders as they were before the library folder (config.json, settings "paths", ps3_dir, mister_dir)."""
    st = _settings() if st is None else st
    cfg, paths = _cfg(), st.get("paths", {})
    out = {}
    for k in SOURCE_KEYS:
        v = paths.get(k) or cfg.get(k)
        out[k] = _abs(v) if v else None
    out["pkg_root"] = _abs(paths.get("pkg_root") or LEGACY_DEFAULT["pkg_root"])
    out["ps3_dir"] = _abs(st.get("ps3_dir") or LEGACY_DEFAULT["ps3_dir"])
    out["mister_dir"] = _abs(st.get("mister_dir") or LEGACY_DEFAULT["mister_dir"])
    out["pkg_subdirs"] = dict(PKG_SUBDIRS_OLD)
    return out


def storage(st: dict | None = None) -> dict:
    """All storage folders: {key: Path or None, "root": library folder or None, "external": {key: Path},
    "pkg_subdirs": {source: subfolder of pkg_root}}."""
    st = _settings() if st is None else st
    paths = st.get("paths", {})
    root = paths.get("library_root")
    if not root:
        return {**legacy_storage(st), "root": None, "external": {}}
    root = _abs(root)
    ext = {k: _abs(v) for k, v in (paths.get("external") or {}).items() if k in SOURCE_KEYS and v}
    out = {k: ext.get(k, root / LAYOUT[k]) for k in (*SOURCE_KEYS, *VERSION_KEYS)}
    out.update(root=root, external=ext, pkg_subdirs=dict(PKG_SUBDIRS))
    return out


def path(key, missing=_UNSET):
    """Folder/file from config.json (storage folders: see storage()). If it is not set: `missing` if given, else a
    path that does not exist (named after the key, so errors say what to fill in)."""
    if key in LAYOUT:
        p = storage().get(key)
        if p:
            return p
    v = _cfg().get(key)
    if v:
        return Path(v) if Path(v).is_absolute() else ROOT / v  # relative = inside the project, as in the manager
    return ROOT / f"_{key}_fehlt_in_manager_config.json" if missing is _UNSET else missing
