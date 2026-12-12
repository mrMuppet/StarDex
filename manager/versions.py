"""Options of the built versions, the same questions for every target (settings "versions"):

  keep       keep the version on the PC after the transfer (False: delete it, build again when needed)
  loudness   target loudness in LUFS, None = leave the sound as it is
  video      PS4: "1080" (original up to 1080p) or "720"; disc_crf: videos inside the PS4 disc pack
  (vocal reduction, settings "adrs", is one option for PS4 and PS3: the PS3 version of a PS2 song is made from
   the PS4 package)

Fixed by the device and only shown: PS3 plays at most 720p, the MiSTer always gets 640x360 MPEG-1, PS4 packages
always stay (the disc pack, PS3 and MiSTer versions of PS2 songs are made from them).

The converters get the options as environment variables (like SINGSTAR_ADRS); every build writes them into its
build.json (sources.write_build), so changing an option marks the versions built with the old one as outdated.
"""
import os

import store

TARGETS = ("ps4", "ps3", "mister")
DEFAULTS = {"ps4": {"keep": True, "loudness": -12.0, "video": "1080", "disc_crf": None},
            "ps3": {"keep": True, "loudness": -10.0},
            "mister": {"keep": True, "loudness": None}}
FIXED = {"ps4": {"keep": "immer – Disc-Pack sowie PS3- und MiSTer-Fassungen von PS2-Songs werden daraus gebaut"},
         "ps3": {"video": "höchstens 720p (1080p bleibt auf der PS3 schwarz)"},
         "mister": {"video": "immer 640×360 MPEG-1 (mehr schafft der MiSTer nicht)"}}
# what was used before the options existed (versions without "opts" in their build.json)
OLD = {"ps4": {"loudness": -12.0, "video": "1080"}, "ps3": {"loudness": -10.0}, "mister": {"loudness": None}}


def get(st: dict | None = None) -> dict:
    """Options per target: settings "versions" over the old single keys over DEFAULTS."""
    st = store.load("settings", {}) if st is None else st
    out = {t: dict(DEFAULTS[t]) for t in TARGETS}
    if "ps3_keep" in st:
        out["ps3"]["keep"] = bool(st["ps3_keep"])
    if st.get("mister_normalize"):
        out["mister"]["loudness"] = -14.0
    if st.get("disc_crf"):
        out["ps4"]["disc_crf"] = st["disc_crf"]
    for t, v in (st.get("versions") or {}).items():
        if t in out:
            out[t].update({k: x for k, x in v.items() if k in DEFAULTS[t]})
    out["ps4"]["keep"] = True
    return out


def clean(b: dict) -> dict:
    """Options from the settings dialog -> stored form (unknown keys dropped, numbers checked)."""
    out = {}
    for t in TARGETS:
        v, o = b.get(t) or {}, {}
        if "keep" in v and t != "ps4":
            o["keep"] = bool(v["keep"])
        if "loudness" in v:
            x = v["loudness"]
            o["loudness"] = None if x in (None, "", "off") else max(-30.0, min(-5.0, float(x)))
        if t == "ps4":
            if v.get("video") in ("1080", "720"):
                o["video"] = v["video"]
            if "disc_crf" in v:
                o["disc_crf"] = int(v["disc_crf"]) if str(v["disc_crf"]).isdigit() else None
        out[t] = o
    return out


def audio_rev() -> int:
    """Revision of the loudness matching (tools/loudness.py REV); versions built with an older one are outdated."""
    import loudness  # tools/, on sys.path via library
    return loudness.REV


def audio_note(rev: int) -> str:
    import loudness
    return loudness.NOTES.get(rev, "verbesserte Tonbearbeitung")


def opts(target: str, src: str | None = None, v: dict | None = None) -> dict:
    """The options that change a built version (written to build.json, compared for "outdated"). "audio": the
    revision of the loudness matching, only where the sound is matched (loudness set)."""
    o = (v or get())[target]
    out = {"loudness": o["loudness"], **({"video": o["video"]} if target == "ps4" and src == "ultrastar" else {})}
    if o["loudness"] is not None:
        out["audio"] = audio_rev()
    return out


def old_opts(target: str, src: str | None = None) -> dict:
    """Versions without "opts" in their build.json: built before the options existed (audio revision 1)."""
    o = OLD[target]
    if target == "ps4":
        return {"loudness": o["loudness"], **({"video": o["video"]} if src == "ultrastar" else {})}
    return {"loudness": o["loudness"]}


def apply_env(v: dict | None = None):
    """For the converters (tools/us_to_ps4.py, ps2_to_ps4.py, ps3_to_ps4.py, to_ps3.py), started from here."""
    v = v or get()
    os.environ["SINGSTAR_LOUDNESS"] = "off" if v["ps4"]["loudness"] is None else str(v["ps4"]["loudness"])
    os.environ["SINGSTAR_MAX_HEIGHT"] = v["ps4"]["video"]
    os.environ["SINGSTAR_PS3_LOUDNESS"] = "off" if v["ps3"]["loudness"] is None else str(v["ps3"]["loudness"])
