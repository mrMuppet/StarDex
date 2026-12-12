"""Loudness matching without pumping: one fixed gain for the whole song, a short peak limiter only where needed.

ffmpeg's loudnorm (even two-pass with linear=true) silently switches to its dynamic mode when the linear gain would
push the true peak above the ceiling: it then rides the level every few seconds, which is audible as instruments
and voices getting louder and quieter (quiet, dynamic songs such as ballads or film music). Here the gain is
computed from the measurement instead; it may push the peaks at most LIMIT_DB over the ceiling (caught by a fast
limiter that touches only the peaks), so quiet songs with high peaks stay below the target rather than being
squashed.

  python loudness.py AUDIO [TARGET]     measurement and the filter that would be used
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

LIMIT_DB = 3.0   # at most this much of the gain may go into peak limiting

# Revision of the loudness matching. Raise it (and add a note) whenever a change makes the sound of new builds
# different: the Song-Manager writes it into every build.json and shows versions built with an older revision as
# outdated (↻), so "Abgleichen" rebuilds them – for every user, after updating StarDex.
REV = 2
NOTES = {2: "Lautstärke-Angleichung ohne Pumpen (Dezember 2026): leise Songs mit großer Dynamik wurden vorher "
            "laufend lauter und leiser geregelt"}


def measure(audio: Path) -> tuple[float, float]:
    """(integrated loudness in LUFS, true peak in dBTP) of the first audio stream."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(audio), "-vn",
                        "-af", "loudnorm=print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    m = json.loads(r.stderr[r.stderr.rindex("{"):r.stderr.rindex("}") + 1])
    return float(m["input_i"]), float(m["input_tp"])


def peak_limiter(peak: float = -1.5) -> str:
    """Fast sample-peak limiter at `peak` dB, without alimiter's own make-up gain."""
    return f"alimiter=limit={10 ** (peak / 20):.4f}:attack=5:release=50:level=false"


def gain_for(measured: float, tp: float, target: float, peak: float = -1.5) -> float:
    return min(target - measured, peak - tp + LIMIT_DB)


def filter_for(audio: Path, target: float, peak: float = -1.5) -> tuple[str, float, float]:
    """(ffmpeg audio filter, measured LUFS, reached LUFS). reached < target: the song's peaks left no more room."""
    measured, tp = measure(audio)
    gain = gain_for(measured, tp, target, peak)
    f = f"volume={gain:.2f}dB"
    if tp + gain > peak:
        f += "," + peak_limiter(peak)
    return f, measured, measured + gain


def report(measured: float, reached: float, target: float) -> str:
    """Build-log text; "X LUFS -> Y LUFS (+g dB)" is parsed by the Song-Manager (quality.py, ps3write.py)."""
    s = f"{measured:.1f} LUFS -> {reached:.1f} LUFS ({reached - measured:+.1f} dB)"
    if reached < target - 0.05:
        s += f", Ziel {target:g} LUFS nicht erreicht (Spitzen, Dynamik erhalten)"
    return s


if __name__ == "__main__":
    src, tgt = Path(sys.argv[1]), float(sys.argv[2]) if len(sys.argv) > 2 else -12.0
    i, p = measure(src)
    f, _, reached = filter_for(src, tgt)
    print(f"{i:.1f} LUFS, true peak {p:.1f} dBTP -> {report(i, reached, tgt)}\n  {f}")
