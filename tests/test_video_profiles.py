"""Video profiles of the MiSTer targets (tools/video_profiles.py, tools/to_mister.py, manager/mister.py, manager/sync.py).

  python -m unittest discover tests        needs ffmpeg and ffprobe, makes its own small clips, converts and sends nothing of
                                          the library (manager/app.py is imported and reads the settings)
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "manager")]
import to_mister  # noqa: E402
import video_profiles as vp  # noqa: E402

STD, LOW = vp.get(), vp.get("mister-low")
REL = "Clip.mister.mpg"


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


class Profiles(unittest.TestCase):
    def test_values(self):
        self.assertEqual((STD.qmin, STD.avg, STD.peak, STD.buf), (2, 4500, 6500, 4000))
        self.assertEqual((LOW.qmin, LOW.avg, LOW.peak, LOW.buf), (4, 1800, 2500, 1835))
        self.assertEqual(vp.get(None, "").key, "mister")
        self.assertRaises(KeyError, vp.get, "unknown")

    def test_command_of_the_standard_is_unchanged(self):
        with mock.patch.object(to_mister, "output_rate", return_value="25/1"):
            cmd = " ".join(to_mister.video_cmd(Path("IN"), Path("OUT")))
        self.assertEqual(cmd, "-i IN -map 0:v:0 -vf scale=640:360:force_original_aspect_ratio=decrease,"
                              "pad=640:360:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=25/1,format=yuv420p -sws_flags lanczos "
                              "-c:v mpeg1video -mbd rd -trellis 2 -cmp 2 -subcmp 2 -dia_size 2 -qmin 2 -b:v 4500k "
                              "-maxrate 6500k -bufsize 4000k -bf 2 -g 15 -an -sn -dn -f mpeg OUT")

    def test_rates(self):
        for rate, want in (("24000/1001", "24000/1001"), ("25/1", "25/1"), ("50/1", "25/1"),
                           ("60000/1001", "30000/1001"), ("60/1", "30/1"), ("15/1", "30/1")):
            with mock.patch.object(to_mister, "_probe", return_value=rate):
                self.assertEqual(to_mister.output_rate(Path("x")), want)

    def test_own_peak_scales(self):
        p = vp.get("mister", 3250)
        self.assertEqual((p.qmin, p.avg, p.peak, p.buf), (2, 2250, 3250, 2000))
        self.assertEqual(vp.get("mister", 6500), STD)
        for bad in (499, 6501, "x"):
            self.assertRaises(ValueError, vp.get, "mister", bad)

    def test_variants_do_not_collide(self):
        ps = [STD, LOW, vp.get("mister", 2500), vp.get("mister-low", 2000), vp.get("mister-low", 6500)]
        self.assertEqual(len({p.tag for p in ps}), len(ps))
        self.assertEqual(len({p.settings for p in ps}), len(ps))
        self.assertEqual(STD.tag, "")
        self.assertEqual(STD.settings, "q2 4500k/6500k rd lanczos")  # as written by StarDex 1.1

    def test_window_peak(self):
        self.assertIsNone(to_mister.window_peak([], 0.04))
        steady = [(k * 0.04, 1000) for k in range(100)]
        self.assertEqual(to_mister.window_peak(steady, 0.04), 200)  # 25 packets of 1000 bytes
        busy = [(None, 5000 if 40 <= k < 65 else 1000) for k in range(100)]  # times missing
        self.assertEqual(to_mister.window_peak(busy, 0.04), 1000)


class Convert(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name)
        ff("-f", "lavfi", "-i", "color=c=navy:s=320x240:r=25:d=2", "-pix_fmt", "yuv420p", cls.base / "calm.mp4")
        ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=2", "-vf", "noise=alls=100:allf=t", "-crf", "12",
           "-pix_fmt", "yuv420p", cls.base / "busy.mp4")
        ff("-f", "lavfi", "-i", "sine=d=2", cls.base / "a.mp3")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(dir=self.base))
        self.src, self.out = self.root / "src", self.root / "cache" / "Song"
        self.src.mkdir()
        (self.src / "a.mp3").write_bytes((self.base / "a.mp3").read_bytes())
        (self.src / "Song.txt").write_text("#TITLE:T\n#ARTIST:A\n#BPM:100\n#MP3:a.mp3\n#VIDEO:Clip.mp4\n: 0 1 0 la\nE\n")
        self.made = 0

    def use(self, clip):
        (self.src / "Clip.mp4").write_bytes((self.base / clip).read_bytes())
        old = time.time() - 1000
        os.utime(self.src / "Clip.mp4", (old, old))

    def run_it(self, p, **kw):
        real = to_mister.video_cmd

        def count(*a):
            self.made += 1
            return real(*a)
        before = self.made
        with mock.patch.object(to_mister, "video_cmd", count):
            r = to_mister.convert(self.src, self.out, profile=p, log=lambda t: None,
                                  variant=to_mister.variant_dir(self.out.parent, p, "Song"), **kw)
        self.assertEqual(to_mister.check_video(r["paths"][REL]), "")
        return r, self.made - before

    def test_switching_both_ways(self):
        self.use("busy.mp4")
        r1, n1 = self.run_it(STD)
        std = r1["paths"][REL].read_bytes()
        r2, n2 = self.run_it(LOW)
        self.assertEqual((n1, n2), (1, 1))
        self.assertNotEqual(r1["paths"][REL], r2["paths"][REL])
        self.assertEqual(r1["paths"]["a.mp3"], r2["paths"]["a.mp3"])  # sound is shared
        self.assertEqual((r1["video"], r2["video"]), (STD.settings, LOW.settings))
        self.assertLess(to_mister.peak_kbit(r2["paths"][REL]), to_mister.peak_kbit(r1["paths"][REL]))
        for p in (STD, LOW, STD):  # both are kept, nothing is made again
            self.assertEqual(self.run_it(p)[1], 0)
        self.assertEqual(r1["paths"][REL].read_bytes(), std)
        self.assertEqual(self.run_it(vp.get("mister-low", 1500))[1], 1)  # other own peak = other file

    def test_low_first_then_standard(self):
        self.use("busy.mp4")
        self.assertEqual(self.run_it(LOW)[1], 1)
        self.assertEqual(self.run_it(STD)[1], 1)
        self.assertEqual(self.run_it(LOW)[1], 0)

    def test_calm_standard_file_is_shared(self):
        self.use("calm.mp4")
        a, _ = self.run_it(STD)
        b, n = self.run_it(LOW)
        self.assertEqual((n, a["paths"][REL]), (0, b["paths"][REL]))
        self.assertEqual(self.run_it(STD)[1], 0)

    def test_files_without_stored_settings_stay_valid(self):
        self.use("busy.mp4")
        self.run_it(STD)
        for side in ({"version": 1, REL: {}}, None):
            if side:
                to_mister.write_side(self.out, side)
            else:
                (self.out / to_mister.SIDECAR).unlink()
            self.assertEqual(self.run_it(STD)[1], 0)
        (self.out / REL).write_bytes(b"broken")
        self.assertEqual(self.run_it(STD)[1], 1)

    def test_other_settings_new_source_and_force(self):
        self.use("calm.mp4")
        self.run_it(STD)
        to_mister.write_side(self.out, {"version": 1, REL: {"video": "something else"}})
        self.assertEqual(self.run_it(STD)[1], 1)
        self.assertEqual(self.run_it(STD, force=True)[1], 1)
        later = time.time() + 100
        os.utime(self.src / "Clip.mp4", (later, later))
        self.assertEqual(self.run_it(STD)[1], 1)
        self.assertEqual(self.run_it(LOW)[1], 1)  # an outdated standard file is not shared

    def test_abort_leaves_no_half_file(self):
        self.use("busy.mp4")
        with self.assertRaises(to_mister.Cancelled):
            to_mister.convert(self.src, self.out, log=lambda t: None, cancelled=lambda: True)
        self.assertEqual([f.name for f in self.out.iterdir() if "mpg" in f.name], [])

    def test_export_and_profile_change(self):
        """The whole way: job -> cache -> console, with a change of the profile in between."""
        import mister
        import sources
        self.use("busy.mp4")
        (self.root / "ftp").mkdir()
        ftp, mem = FakeFtp(self.root / "ftp"), {}
        con = {"id": "m", "type": "mister", "name": "M", "host": "x", "root": "/games/StarCore"}
        song = {"id": 45001, "artist": "A", "title": "T", "sources": {}}
        src = {"kind": "ultrastar", "folder": str(self.src), "txt": str(self.src / "Song.txt")}
        st = {"dir": str(self.root / "cache"), "loudness": None, "keep": True}
        with mock.patch.object(mister, "connect", lambda c, timeout=0: ftp), \
                mock.patch.object(mister, "source", lambda s: src), mock.patch.object(mister, "settings", lambda: st), \
                mock.patch.object(mister, "scan"), mock.patch.object(sources, "write_build"), \
                mock.patch.object(mister.store, "load", lambda n, d: mem.get(n, d)), \
                mock.patch.object(mister.store, "save", mem.__setitem__), mock.patch.object(mister.store, "log"):
            def export(**settings):
                con.update(settings)
                ftp.sent.clear()
                job = mister.ExportJob({"consoles": [con]}, "m", [song], restart=False)
                job.run()
                self.assertEqual(job.errors, [])
                p = mister.profile(con)
                sent = mem["mister_m"]["45001"]
                self.assertEqual(sent["video"], p.settings)
                self.assertIsNone(mister.profile_stale(sent, p))
                return list(ftp.sent), (ftp.root / "games/StarCore/src" / REL).read_bytes()
            first, std = export()
            self.assertEqual(sorted(first), sorted(["Song.txt", "a.mp3", REL]))
            self.assertEqual(export()[0], [])  # nothing changed: nothing sent
            self.assertEqual(mister.profile_preview({**con, "video_profile": "mister-low"}, [song]),
                             {"total": 1, "convert": 1, "ready": 0})
            sent, low = export(video_profile="mister-low")
            self.assertEqual(sent, [REL])  # only the video
            self.assertNotEqual(std, low)
            self.assertEqual(mister.profile_preview({**con, "video_profile": "mister"}, [song]),
                             {"total": 1, "convert": 0, "ready": 1})
            sent, back = export(video_profile="mister")
            self.assertEqual((sent, back), ([REL], std))


class PerConsole(unittest.TestCase):
    def test_stale_in_both_directions(self):
        import mister
        import sync
        self.assertEqual(mister.profile({}), STD)  # targets from before the profiles
        self.assertEqual(mister.profile({"video_profile": "gone"}), STD)
        self.assertIsNone(mister.profile_stale({"time": 1}, STD))  # sent before the profiles
        self.assertIsNone(mister.profile_stale(None, STD))
        self.assertTrue(mister.profile_stale({"time": 1}, LOW))
        self.assertTrue(mister.profile_stale({"video": LOW.settings}, STD))
        self.assertIsNone(mister.profile_stale({"video": LOW.settings}, LOW))
        self.assertIsNone(mister.profile_stale({"video": ""}, LOW))  # song without video
        c = sync.cell("yes", {"state": "built"}, outdated=mister.profile_stale({}, LOW))
        self.assertEqual(sync.state(c, True), "stale")

    def test_settings_dialog(self):
        import app
        x = {"type": "mister", "host": "127.0.0.1"}
        c = app.clean_consoles([x])[0]
        self.assertEqual((c["video_profile"], c["video_peak"]), ("mister", None))
        c = app.clean_consoles([{**x, "video_profile": "mister-low", "video_peak": "2000"}])[0]
        self.assertEqual((c["video_profile"], c["video_peak"]), ("mister-low", 2000))
        for bad in ({"video_peak": "9000"}, {"video_profile": "nope"}):
            self.assertRaises(ValueError, app.clean_consoles, [{**x, **bad}])


class FakeFtp:
    """The few FTP commands mister.ExportJob uses, on a local folder."""
    def __init__(self, root):
        self.root, self.sent = Path(root), []

    def p(self, path):
        return self.root / path.strip("/")

    def mlsd(self, path, facts):
        import ftplib
        if not self.p(path).is_dir():
            raise ftplib.error_perm("550")
        for f in self.p(path).iterdir():
            st = f.stat()
            yield f.name, {"type": "dir" if f.is_dir() else "file", "size": str(st.st_size),
                           "modify": time.strftime("%Y%m%d%H%M%S", time.gmtime(st.st_mtime))}

    def mkd(self, path):
        import ftplib
        try:
            self.p(path).mkdir()
        except OSError:
            raise ftplib.error_perm("550") from None

    def rename(self, a, b):
        self.p(a).rename(self.p(b))

    def delete(self, path):
        self.p(path).unlink()

    def rmd(self, path):
        self.p(path).rmdir()

    def storbinary(self, cmd, fh, blocksize=0, callback=None):
        data = fh.read()
        self.p(cmd[5:]).write_bytes(data)
        self.sent.append(Path(cmd).name)
        callback(data)

    def sendcmd(self, cmd):
        import calendar
        _, when, path = cmd.split(" ", 2)
        ts = calendar.timegm(time.strptime(when, "%Y%m%d%H%M%S"))
        os.utime(self.p(path), (ts, ts))

    def quit(self):
        pass


if __name__ == "__main__":
    unittest.main()
