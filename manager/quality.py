"""Problem list per song ("Baustellen"): [{"level": "error"|"warn"|"info", "code", "text"}]."""
import re


GAP_WARN_MS = 50      # UltraStar #GAP rounding error reported by us_to_ps4.py
MIN_HEIGHT = 400      # below: low-resolution video (PS3 standard is 720x404)
BOOST_WARN_DB = 8     # loudness raised by more than this: noisy source likely


def _gain(loud: str) -> float | None:
    m = re.search(r"\(([+-][\d.]+) dB\)", loud or "")
    if m:
        return float(m.group(1))
    m = re.search(r"(-?[\d.]+) LUFS -> (-?[\d.]+) LUFS", loud or "")
    return float(m.group(2)) - float(m.group(1)) if m else None


def issues(s: dict) -> list[dict]:
    out = []

    def add(level, code, text):
        out.append({"level": level, "code": code, "text": text})

    reports = [p.get("report", {}) for p in s["pkgs"].values()]
    us = s["sources"].get("ultrastar") or {}
    if us.get("new"):
        add("warn", "new", "Neuer UltraStar-Song, noch nicht umgewandelt"
            + (" (Duett – Konverter unterstützt P1/P2 noch nicht)" if us.get("duet") else ""))
    elif not s["pkg"]:
        why = next((r.get("skip") or r.get("error") for r in reports if r.get("skip") or r.get("error")), "")
        add("error", "nopkg", "Kein PS4-Paket" + (f": {why}" if why else ""))
    for r in reports:
        if r.get("error"):
            add("error", "build", f"Letzter Bau fehlgeschlagen: {r['error'][:160]}")
    us = s["sources"].get("ultrastar")
    if us and not us.get("exists"):
        add("warn", "usmissing", "UltraStar-Ordner fehlt")
    if us and us.get("exists") and not us.get("cover"):
        add("warn", "nocover", "UltraStar-Song ohne Cover")
    rep = (s["pkg"] or {}).get("report", {})
    m = re.match(r"([+-]?\d+) ms", rep.get("gap_error", ""))
    if m and abs(int(m.group(1))) >= GAP_WARN_MS:
        add("warn", "timing", f"Timing-Rundungsfehler {rep['gap_error']} (GAP prüfen)")
    size = rep.get("size") or s["meta"].get("size") or ""
    src_video = rep.get("video", "")
    m = re.match(r"(\d+)x(\d+)", size) or re.match(r"(\d+)x(\d+) ->", src_video)
    if m and int(m.group(2)) < MIN_HEIGHT:
        add("info", "lowres", f"Video nur {m.group(1)}×{m.group(2)}")
    g = _gain(rep.get("loudness", ""))
    if g is not None and g > BOOST_WARN_DB:
        add("info", "quiet", f"Ton um {g:+.1f} dB angehoben (leise Quelle)")
    u = s.get("usdb")
    if u and u.get("update"):
        import datetime
        when = datetime.datetime.fromtimestamp(u["update"]["lastchange"]).strftime("%d.%m.%Y")
        add("warn", "usdbupdate", f"Neue Version bei USDB vom {when} – im Detailfenster „Neu von USDB laden“")
    if u:
        if u.get("votes", 0) >= 3 and u.get("rating", 5) < 3:
            add("warn", "usdbrating", f"USDB-Bewertung nur {u['rating']:g} Sterne ({u['votes']} Stimmen)")
        if u.get("problem_hints"):
            add("info", "usdbcomments", f"USDB-Kommentare melden Probleme ({len(u['problem_hints'])}): "
                + "; ".join(c["text"][:70] for c in u["problem_hints"][:2]))
        if u.get("gap_hints"):
            add("info", "usdbgap", "USDB-Kommentar nennt anderen GAP: "
                + ", ".join(f"{g['gap']} ms ({g['user']})" for g in u["gap_hints"][:3]) + " – im Timing-Regler prüfen")
    if s.get("dupes"):
        add("warn", "dupe", "Mögliche Dublette von ID " + ", ".join(map(str, s["dupes"])))
    if s["id"] > 0 and (not s.get("editions") or any(e.startswith("unbekannt") for e in s["editions"])):
        add("info", "noedition", "Edition unbekannt")
    weak_video(s, add)
    return out


def weak_video(s: dict, add):
    """Weak re-encoded videos (manager/mediacheck.py, measured in the background; unknown until then).
    PS3 library copy: replaced automatically when syncing if a better source is there. UltraStar video: only a hint,
    the user decides whether the other source should become the master."""
    import mediacheck
    import sources
    for src in ("ps3lib", "ultrastar"):
        m = mediacheck.source_info(s, src)
        if not mediacheck.weak(m):
            continue
        text = f"Video aus {sources.LABEL[src]} schwach ({mediacheck.describe(m)})"
        if src == "ps3lib":
            dest = sources.ps3(s)  # the song's PS3 version is made from this source (its master, if possible)
            if dest and dest != "ps3lib":
                # StarDex replaces it on the devices by itself (engine.py): nothing for the user to do
                add("info", "weakvideo", f"{text} – StarDex ersetzt es auf den Geräten von selbst durch die Fassung "
                    f"aus {sources.LABEL[dest]}")
            else:
                add("info", "weakvideo", f"{text}, keine deutlich bessere Quelle")
            continue
        b = mediacheck.better_source(s, m, [k for k in sources.usable(s) if k != src])
        if b:
            add("warn", "weakvideo", f"{text} – {sources.LABEL[b]} hat das bessere Video (als Master-Quelle wählen)")
