"""Video quality verdicts (manager/mediacheck.py) and what they change: master source, PS3 cells, PS2 skip.

  python -m unittest discover tests        needs ffmpeg/ffprobe for the probe test, touches nothing of the library
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "manager")]
import mediacheck as mc  # noqa: E402
import sources  # noqa: E402
import sync  # noqa: E402

TOOLBOX = {"w": 720, "h": 404, "kbit": 366, "sony": False}
SONY = {"w": 720, "h": 404, "kbit": 9998, "sony": True}
US_HD = {"w": 1920, "h": 1080, "kbit": 4000, "sony": False}
US_YT = {"w": 1280, "h": 720, "kbit": 1167, "sony": False}
STILL = {"w": 1920, "h": 1080, "kbit": 30, "sony": False}


def song(**src):
    s = {"id": 45001, "ps3_id": 60001, "sources": {}}
    for k, v in src.items():
        s["sources"][k] = v
    return s


class Verdicts(unittest.TestCase):
    def test_weak(self):
        self.assertTrue(mc.weak(TOOLBOX))
        self.assertFalse(mc.weak(SONY))  # originals never
        self.assertFalse(mc.weak(US_HD))
        self.assertFalse(mc.weak({"w": 1920, "h": 1080, "kbit": 2500, "sony": False}))  # fine 1080p
        self.assertTrue(mc.weak(STILL))
        self.assertFalse(mc.weak(None))

    def test_better(self):
        self.assertTrue(mc.better(SONY, TOOLBOX))
        self.assertTrue(mc.better(mc.PS2, TOOLBOX))  # 640x336 original vs 720x404 re-encode
        self.assertTrue(mc.better(US_HD, TOOLBOX))
        self.assertFalse(mc.better(US_YT, TOOLBOX))  # same weak YouTube material
        self.assertFalse(mc.better({"w": 1920, "h": 1080, "kbit": 60, "sony": False}, STILL))
        self.assertFalse(mc.better({"w": 320, "h": 180, "kbit": 5000, "sony": False}, TOOLBOX))  # too small

    def test_probe_and_cache(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "v.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=1",
                            "-pix_fmt", "yuv420p", str(p)], check=True)
            with mock.patch.object(mc, "_cache", {}), mock.patch.object(mc.store, "save"):
                self.assertIsNone(mc.info(p))
                self.assertEqual(mc.measure([str(p), str(p)]), 1)
                m = mc.info(p)
                self.assertEqual((m["w"], m["h"], m["sony"]), (320, 180, False))
                self.assertEqual(mc.measure([str(p)]), 0)  # cached
                p.write_bytes(p.read_bytes() + b"\0" * 10)
                self.assertIsNone(mc.info(p))  # changed file: measured again


class Effects(unittest.TestCase):
    def setUp(self):
        self.m = {}
        patch = mock.patch.object(mc, "info", lambda p: self.m.get(str(p)) if p else None)
        patch.start()
        self.addCleanup(patch.stop)
        mock.patch.object(sources, "choices", lambda: {}).start()
        self.addCleanup(mock.patch.stopall)

    def lib(self, m):
        self.m[str(Path("L") / "video.mp4")] = m
        return {"id": 60001, "dir": "L"}

    def test_master_moves_from_weak_library_copy_to_ps2(self):
        s = song(ps3lib=self.lib(TOOLBOX), ps2={"skip": "in der PS3-Bibliothek"})
        self.assertEqual(sources.master(s, {}), ("ps2", False))
        self.assertIn("ps2", sources.ps3_allowed(s))
        s = song(ps3lib=self.lib(SONY), ps2={"skip": "in der PS3-Bibliothek"})
        self.assertEqual(sources.master(s, {}), ("ps3lib", False))  # Sony copy: disc stays skipped
        self.assertNotIn("ps2", sources.usable(s))
        s = song(ps3lib=self.lib(TOOLBOX), ps2={"skip": "in der PS3-Bibliothek"})
        self.assertEqual(sources.master(s, {"45001": "ps3lib"}), ("ps3lib", True))  # the user's choice wins

    def test_ps3_cell(self):
        s = song(ps3lib=self.lib(TOOLBOX), ultrastar={"txt": "x", "exists": True})
        s["fmt"] = {"ps3": {"src": "ultrastar", "state": "buildable"}}
        self.assertIn("UltraStar", sync.ps3_outdated(s, {}))
        self.assertIsNone(sync.ps3_outdated(s, {"60001": {}}))  # StarDex wrote it: its own version is there
        c = sync.cell("yes", s["fmt"]["ps3"], outdated=sync.ps3_outdated(s, {}))
        self.assertEqual(sync.state(c, True), "stale")
        s["sources"]["ps3lib"] = self.lib(SONY)
        self.assertIsNone(sync.ps3_outdated(s, {}))  # Sony originals stay
        s["sources"]["ps3lib"] = self.lib(None)
        self.assertIsNone(sync.ps3_outdated(s, {}))  # not measured yet
        s["sources"]["ps3lib"] = self.lib(TOOLBOX)
        s["fmt"]["ps3"]["src"] = "ps3lib"
        self.assertIsNone(sync.ps3_outdated(s, {}))

    def test_ps3_version_built_after_the_transfer(self):
        """16.12.: a sync rebuilt 193 PS3 versions, the upload failed – the PS3 kept the old ones, shown as ok."""
        import json
        s = song(ultrastar={"txt": "x", "exists": True})
        s["fmt"] = {"ps3": {"src": "ultrastar", "state": "built"}}
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "60001").mkdir()
            (Path(d) / "60001" / "build.json").write_text(json.dumps({"time": 2000}), "utf-8")
            self.assertIn("ältere Fassung", sync.ps3_outdated(s, {"60001": {"time": 1000}}, Path(d)))
            self.assertIsNone(sync.ps3_outdated(s, {"60001": {"time": 2001}}, Path(d)))  # sent after the build
            self.assertIsNone(sync.ps3_outdated(s, {"60001": {}}, Path(d)))  # written before times were kept
            self.assertIsNone(sync.ps3_outdated(s, {"60001": {"time": 1000}}, Path(d) / "nothing"))  # not kept
            c = sync.cell("yes", s["fmt"]["ps3"], outdated=sync.ps3_outdated(s, {"60001": {"time": 1000}}, Path(d)))
            self.assertEqual(sync.state(c, True), "stale")


if __name__ == "__main__":
    unittest.main()
