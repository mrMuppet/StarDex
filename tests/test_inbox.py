"""UltraStar inbox (manager/inbox.py): check, unzip, take over and replace. Works in temporary folders only."""
import os
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "manager"))
import inbox  # noqa: E402
import store  # noqa: E402

TXT = """#TITLE:{title}
#ARTIST:{artist}
#MP3:{audio}
#BPM:300
#GAP:1000
#GENRE:{genre}
{extra}: 0 4 5 Hal
: 4 4 7 lo
* 8 4 7 du
R 12 4 7 yo
- 20
F 24 4 0 la
E
"""


def song(folder: Path, artist="Künstlerin", title="Lied", audio="Lied.mp3", genre="Hip-Hop", extra="", files=()):
    folder.mkdir(parents=True)
    (folder / f"{artist} - {title}.txt").write_text(TXT.format(**locals()), "utf-8")
    for f in (audio, *files):
        (folder / f).write_bytes(b"x")
    old = time.time() - 60  # older than inbox.SETTLE
    for p in [folder, *folder.iterdir()]:
        os.utime(p, (old, old))
    return folder


class Inbox(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.box, self.lib = self.tmp / "eingang", self.tmp / "ultrastar"
        self.lib.mkdir()
        self.cfg = {"ultrastar_inbox": str(self.box), "ultrastar_dir": str(self.lib)}
        self.saved = store.backups, store.log
        store.backups = lambda: self.tmp / "backups"
        store.log = lambda *a, **k: None

    def tearDown(self):
        store.backups, store.log = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_check_reports_what_the_converter_uses(self):
        inbox.inbox_dir(self.cfg)
        song(self.box / "a", audio="Lied’s.mp3", extra="#PERFORMANCETYPE:FEMALE_SOLO\n",
             files=("Lied [Instrumental].mp3", "Lied.mp4", "cover.jpg"))
        (e,) = inbox.scan(self.cfg, {})["songs"]
        self.assertTrue(e["ok"], e)
        self.assertEqual(e["audio"], "Lied’s.mp3")
        self.assertEqual((e["singstar_genre"], e["performer"]), ("Rap", "Sängerin"))
        self.assertEqual(e["notes"], {"all": 5, "golden": 1, "rap": 1, "freestyle": 1})
        self.assertEqual(e["target"], "Künstlerin - Lied")
        self.assertNotIn("replaces", e)

    def test_problems_block_the_song(self):
        inbox.inbox_dir(self.cfg)
        d = song(self.box / "kaputt", audio="x.txt")  # no audio file at all
        (d / "x.txt").unlink()
        (e,) = inbox.scan(self.cfg, {})["songs"]
        self.assertFalse(e["ok"])
        self.assertIn("keine Audiodatei", e["errors"])
        self.assertEqual(inbox.take(self.cfg, {}, [e["id"]])[0]["error"], "keine Audiodatei")
        self.assertTrue(d.is_dir())

    def test_folder_still_written_waits(self):
        inbox.inbox_dir(self.cfg)
        d = song(self.box / "neu")
        (d / "Lied.mp4").write_bytes(b"x")  # just now
        (e,) = inbox.scan(self.cfg, {})["songs"]
        self.assertTrue(e.get("busy"))
        self.assertFalse(e["ok"])

    def test_zip_and_collection(self):
        src = song(self.tmp / "z" / "Band - Hit", artist="Band", title="Hit", audio="Hit.mp3")
        inbox.inbox_dir(self.cfg)
        with zipfile.ZipFile(self.box / "pack.zip", "w") as z:
            for f in src.iterdir():
                z.write(f, f"Band - Hit/{f.name}")
        for sub in ("x", "y"):
            song(self.box / "sammlung" / sub, title=f"Lied {sub}")
        songs = inbox.scan(self.cfg, {})["songs"]
        self.assertEqual(sorted(e["id"] for e in songs), ["pack/Band - Hit", "sammlung/x", "sammlung/y"])
        self.assertTrue((self.box / "_erledigt" / "pack.zip").exists())

    def test_take_new_and_replace(self):
        inbox.inbox_dir(self.cfg)
        song(self.box / "a")
        (r,) = inbox.take(self.cfg, {}, ["a"])
        self.assertEqual((r["folder"], r["replaced"]), ("Künstlerin - Lied", None))
        self.assertTrue((self.lib / "Künstlerin - Lied" / "Lied.mp3").exists())
        self.assertFalse((self.box / "a").exists())
        # the same song again (other folder name, e.g. Song Studio): replaces the library folder, keeps the id
        song(self.box / "Lied v2", files=("neu.txt",))
        known = {"Künstlerin - Lied": {"id": 45301, "folder": str(self.lib / "Künstlerin - Lied")}}
        (r,) = inbox.take(self.cfg, known, ["Lied v2"])
        self.assertEqual((r["folder"], r["replaced"]), ("Künstlerin - Lied", 45301))
        self.assertTrue((self.lib / "Künstlerin - Lied" / "neu.txt").exists())
        self.assertEqual(len(list((self.tmp / "backups" / "ultrastar").iterdir())), 1)

    def test_take_stays_inside_the_inbox(self):
        inbox.inbox_dir(self.cfg)
        song(self.tmp / "draussen")
        self.assertEqual(inbox.take(self.cfg, {}, ["../draussen"])[0]["error"], "nicht im Eingang")
        self.assertTrue((self.tmp / "draussen").is_dir())


if __name__ == "__main__":
    unittest.main()
