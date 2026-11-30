"""SingStar melody (PS2/PS3/PS4 melody*.xml) -> UltraStar .txt.

Used to bring SingStar songs to players that read UltraStar folders (MiSTer StarCore, tools/to_mister.py). The
audio stays in the SingStar video.mp4 (one file for sound and picture), so the .txt names it for #AUDIO/#MP3 and
#VIDEO with #VIDEOGAP 0.

Mapping (docs/FORMAT.md "melody_1.xml -> UltraStar"):
- one SingStar tick = one UltraStar beat: #BPM = Tempo * ticks per quarter / 4 (Demisemiquaver 8, Semiquaver 4);
  tempo changes (<TEMPO> in a note) are converted through absolute time, so the timing stays exact
- MidiNote 0 = rest, pitch = MidiNote - 60; Bonus -> '*', FreeStyle -> 'F', Rap -> 'R' (Rap + Bonus -> 'G')
- "wil -" = syllable, the word goes on; "-" alone = held syllable ('~')
- <SENTENCE> -> line break; two <TRACK>s (real duet, two voices) -> P1 / P2. A single track split into
  Singer="Solo 1/Solo 2/Group" is SingStar's alternating mode with one voice: stays a solo song.

  python tools/ss_to_us.py MELODY.xml OUT.txt --artist A --title T [--audio video.mp4]
"""
from __future__ import annotations

import argparse
import html
import re
import sys
from pathlib import Path

TICKS_PER_QUARTER = {"Demisemiquaver": 8, "Semiquaver": 4}


def read_melody(path: Path) -> str:
    raw = path.read_bytes()
    m = re.match(rb'<\?xml[^>]*encoding="([^"]+)"', raw)
    enc = m.group(1).decode() if m else "utf-8"
    try:
        return raw.decode(enc)
    except (LookupError, UnicodeDecodeError):
        return raw.decode("cp1252", errors="replace")


def _attrs(tag: str) -> dict:
    return {k: html.unescape(v) for k, v in re.findall(r'(\w+)="([^"]*)"', tag)}


def tracks(melody: str) -> list[dict]:
    """[{name, artist, body}] - one entry for single-track melodies (with or without a <TRACK> tag)."""
    found = list(re.finditer(r"<TRACK\b([^>]*?)(/?)>", melody))
    if len(found) < 2:
        a = _attrs(found[0].group(1)) if found else {}
        return [{"name": a.get("Name", "Player1"), "artist": a.get("Artist", ""), "body": melody}]
    out = []
    for i, m in enumerate(found):
        end = found[i + 1].start() if i + 1 < len(found) else len(melody)
        a = _attrs(m.group(1))
        out.append({"name": a.get("Name", f"Player{i + 1}"), "artist": a.get("Artist", ""), "body": melody[m.end():end]})
    return out


def is_duet(melody: str) -> bool:
    """Real duet: two tracks with notes of their own (two different voices)."""
    ts = tracks(melody)
    return len(ts) > 1 and all(re.search(r'MidiNote="[1-9]', t["body"]) for t in ts[:2])


def _track_notes(body: str, tempo: float, tpq: int) -> list[list[dict]]:
    """Sentences of one track: [[{t0, t1 (seconds), midi, lyric, kind}], ...] (sung notes only)."""
    tick = 60.0 / (tempo * tpq)
    t = 0.0
    lines = []
    for sent in re.findall(r"<SENTENCE\b[^>]*>(.*?)</SENTENCE>", body, re.S):
        cur = []
        for m in re.finditer(r"<NOTE\b([^>]*?)(/>|>(.*?)</NOTE>)", sent, re.S):
            a = _attrs(m.group(1))
            inner = m.group(3) or ""
            tm = re.search(r'<TEMPO\b[^>]*Tempo="([\d.]+)"[^>]*?(?:Resolution="(\w+)")?', inner)
            if tm:
                tick = 60.0 / (float(tm.group(1)) * TICKS_PER_QUARTER.get(tm.group(2) or "", tpq))
            d = int(a.get("Duration", "0") or 0) * tick
            midi = int(a.get("MidiNote", "0") or 0)
            if midi > 0:
                kind = ":"
                if a.get("Rap") == "Yes":
                    kind = "G" if a.get("Bonus") == "Yes" else "R"
                elif a.get("FreeStyle") == "Yes":
                    kind = "F"
                elif a.get("Bonus") == "Yes":
                    kind = "*"
                cur.append({"t0": t, "t1": t + d, "midi": midi, "lyric": a.get("Lyric", ""), "kind": kind,
                            "line": len(lines)})
            t += d
        if cur:
            lines.append(cur)
    return lines


HELD = "-"
_WORD = re.compile(r"[^\w']+")


def _key(w: str) -> str:
    return _WORD.sub("", w).lower()


def words(melody: str) -> set[str]:
    """Words whose boundaries are certain: syllable chains ("moun -", "tain") without a held note in between.
    Before a held note SingStar always writes " -", whether the word goes on or not, so those chains are left out."""
    out, cur, clean = set(), "", True
    for ly in re.findall(r'<NOTE\b[^>]*MidiNote="[1-9]\d*"[^>]*Lyric="([^"]*)"', melody):
        ly = html.unescape(ly)
        if ly.strip() == HELD:
            clean = False
            continue
        if ly.endswith(" -"):
            cur += ly[:-2]
            continue
        w = _key(cur + ly)
        if clean and w:
            out.add(w)
        cur, clean = "", True
    return out


def us_words(txt: str) -> set[str]:
    """Words of an UltraStar .txt (spaces mark word ends there)."""
    text = "".join(m.group(1) for m in re.finditer(r"^[:*FRG] +-?\d+ +\d+ +-?\d+ ?(.*)$", txt, re.M))
    return {_key(w) for w in text.replace("~", "").split() if _key(w)}


def _texts(notes: list[dict], vocab: set[str]) -> list[str]:
    """UltraStar texts of one voice (all lines flattened; line ends always end a word).
    A held note after "X -" ends the word if X and the next word are known words and X + it is none (vocab)."""
    out = [""] * len(notes)
    word = ""  # syllables of the current word so far
    for i, n in enumerate(notes):
        ly = n["lyric"]
        nxt = notes[i + 1] if i + 1 < len(notes) else None
        last_in_line = nxt is None or nxt["line"] != n["line"]
        if ly.strip() == HELD:
            if last_in_line:
                out[i] = "~ "
                word = ""
                continue
            if nxt["lyric"].strip() == HELD:
                out[i] = "~"
                continue
            # next real syllable: same word or a new one?
            y, j = "", i + 1
            while j < len(notes) and notes[j]["line"] == n["line"]:
                t = notes[j]["lyric"]
                if t.strip() == HELD:
                    break
                y += t[:-2] if t.endswith(" -") else t
                if not t.endswith(" -"):
                    break
                j += 1
            first = nxt["lyric"].lstrip()[:1]
            # new word only if both parts are words and together they are none ("I" + "love", not "wil" + "derness")
            join = not first.isupper() and (_key(word + y) in vocab
                                            or not (_key(word) in vocab and _key(y) in vocab))
            out[i] = "~" if join else "~ "
            if not join:
                word = ""
            continue
        if ly.endswith(" -") and not last_in_line:
            out[i] = ly[:-2]
            word += ly[:-2]
        else:
            out[i] = (ly[:-2] if ly.endswith(" -") else ly.rstrip()) + " "
            word = ""
    return out


def convert(melody: str, artist: str, title: str, audio: str = "video.mp4", video: str | None = "video.mp4",
            extra: dict | None = None, vocab: set[str] | None = None) -> str:
    """UltraStar .txt text for a SingStar melody. vocab: known words (lower case) to place word ends after held
    notes; the song's own certain words are always added."""
    vocab = (vocab or set()) | words(melody)
    head = re.search(r"<MELODY\b[^>]*>", melody)
    h = _attrs(head.group(0)) if head else {}
    tempo = float(h.get("Tempo", "120"))
    tpq = TICKS_PER_QUARTER.get(h.get("Resolution", "Semiquaver"), 4)
    bpm = tempo * tpq / 4  # 1 tick = 1 beat (an UltraStar beat is a quarter of a #BPM beat)
    beat = 60.0 / (bpm * 4)
    ts = tracks(melody)
    duet = is_duet(melody)
    voices = [v for v in (_track_notes(t["body"], tempo, tpq) for t in ts) if v]
    if not voices:
        raise ValueError("Melodie ohne gesungene Noten")
    voices = voices[:2] if duet else voices[:1]  # two tracks, one of them empty: a solo song
    first = min(ln[0][0]["t0"] for ln in voices if ln)
    gap_ms = round(first * 1000)
    out = [f"#TITLE:{title}", f"#ARTIST:{artist}"]
    for k, v in (extra or {}).items():
        if v:
            out.append(f"#{k}:{v}")
    out += [f"#MP3:{audio}", f"#AUDIO:{audio}"]
    if video:
        out += [f"#VIDEO:{video}", "#VIDEOGAP:0"]
    out += [f"#BPM:{bpm:g}".replace(".", ","), f"#GAP:{gap_ms}"]
    if duet:
        out += [f"#DUETSINGERP1:{ts[0]['artist'] or 'P1'}", f"#DUETSINGERP2:{ts[1]['artist'] or 'P2'}"]

    def b(sec: float) -> int:
        return round((sec - gap_ms / 1000) / beat)

    for vi, lines in enumerate(voices):
        if duet:
            out.append(f"P{vi + 1}")
        last_end = None
        texts = iter(_texts([n for ln in lines for n in ln], vocab))
        for li, ln in enumerate(lines):
            if li:
                out.append(f"- {last_end}")  # line break where the previous line ends
            for n in ln:
                s, e = b(n["t0"]), b(n["t1"])
                if last_end is not None and s < last_end:
                    s = last_end  # rounding after tempo changes must not overlap
                length = max(1, e - s)
                out.append(f"{n['kind']} {s} {length} {n['midi'] - 60} {next(texts)}")
                last_end = s + length
    out.append("E")
    return "\n".join(out) + "\n"


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("melody")
    ap.add_argument("out")
    ap.add_argument("--artist", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--audio", default="video.mp4")
    a = ap.parse_args(argv)
    Path(a.out).write_text(convert(read_melody(Path(a.melody)), a.artist, a.title, a.audio, a.audio), "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
