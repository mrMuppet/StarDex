"""Video profiles of the StarCore targets: one entry per kind of device, all numbers in one place.

A target (console of type "mister") has a profile and optionally its own peak bitrate; average and buffer then scale in
the same proportion (same rule as karaoke-mister/tools/convert/mister_convert.py --quality/--maxrate). Another device
with MPEG-1 video is one more entry in PROFILES. The format itself (MPEG-1 system stream, exactly 640x360, <= 30 fps) is
in to_mister.py and the same for all of them.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

DEFAULT = "mister"
PEAK_RANGE = (500, 6500)  # kbit/s; the format allows no higher peak


@dataclass(frozen=True)
class Profile:
    key: str
    label: str   # German, for the settings (English: manager/i18n.js)
    note: str
    qmin: int    # best quantiser allowed
    avg: int     # kbit/s, average target for content that qmin would make bigger
    peak: int    # kbit/s (-maxrate)
    buf: int     # kbit, VBV buffer (-bufsize)

    @property
    def settings(self) -> str:
        """What is stored with every converted file and compared: another text = convert again. The text of "mister" is
        the one StarDex 1.1 already wrote, so those files stay valid."""
        std = PROFILES[self.key]
        own_buf = "" if self.buf == std.buf else f" buf{self.buf}k"
        return f"q{self.qmin} {self.avg}k/{self.peak}k{own_buf} rd lanczos"

    @property
    def tag(self) -> str:
        """Folder of this variant in the cache; "" = the standard files in the song folder itself."""
        if self == PROFILES[DEFAULT]:
            return ""
        return self.key if self == PROFILES[self.key] else f"{self.key}-{self.peak}k"

    def args(self) -> list[str]:
        return ["-qmin", str(self.qmin), "-b:v", f"{self.avg}k", "-maxrate", f"{self.peak}k", "-bufsize", f"{self.buf}k"]


PROFILES = {p.key: p for p in (
    Profile("mister", "MiSTer (Standard)", "beste Qualität, bis 6,5 Mbit/s", qmin=2, avg=4500, peak=6500, buf=4000),
    Profile("mister-low", "MiSTer, niedrige Bitrate", "für langsamere Systeme, bis 2,5 Mbit/s",
            qmin=4, avg=1800, peak=2500, buf=1835),
)}


def check_peak(value) -> int | None:
    """Own peak bitrate from the settings: None/"" = the profile's own. ValueError (German) if out of range."""
    if value in (None, ""):
        return None
    try:
        v = int(str(value).strip())
    except ValueError:
        raise ValueError(f"Spitzenbitrate ungültig: {value}") from None
    if not PEAK_RANGE[0] <= v <= PEAK_RANGE[1]:
        raise ValueError(f"Spitzenbitrate muss zwischen {PEAK_RANGE[0]} und {PEAK_RANGE[1]} kbit/s liegen")
    return v


def get(key: str | None = None, peak=None) -> Profile:
    """Profile of a target. KeyError for an unknown key."""
    p, v = PROFILES[key or DEFAULT], check_peak(peak)
    if v is None or v == p.peak:
        return p
    return replace(p, avg=p.avg * v // p.peak, peak=v, buf=p.buf * v // p.peak)
