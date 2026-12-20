"""Own video for a USDB song (manager/usdbdl.py): address check and what the downloader is given.

  python -m unittest discover tests        touches nothing of the library (store is patched)
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "manager")]
import usdbdl  # noqa: E402


class OwnVideo(unittest.TestCase):
    def test_addresses(self):
        want = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        for u in ("dQw4w9WgXcQ", "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10s", "https://youtu.be/dQw4w9WgXcQ?si=x",
                  "https://www.youtube.com/shorts/dQw4w9WgXcQ", "https://m.youtube.com/watch?feature=x&v=dQw4w9WgXcQ",
                  " https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ "):
            self.assertEqual(usdbdl.clean_video_url(u), want, u)
        self.assertEqual(usdbdl.clean_video_url("https://vimeo.com/12345"), "https://vimeo.com/12345")
        for bad in ("", "kein link", "ftp://x"):
            self.assertIsNone(usdbdl.clean_video_url(bad))

    def test_passed_to_the_downloader(self):
        mem = {}
        with mock.patch.object(usdbdl.store, "load", lambda n, d=None: mem.get(n, d)), \
                mock.patch.object(usdbdl.store, "save", mem.__setitem__):
            usdbdl.set_own_video(123, "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
            self.assertEqual(usdbdl.own_videos(), {"123": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"})
            job = usdbdl.USDBDownloadJob({"ultrastar_dir": "x"}, [123, 456])
            seen = {}

            class Stop(Exception):
                pass

            def popen(cmd, **kw):
                seen["cmd"] = cmd
                raise Stop
            mem["secrets"] = {"usdb_user": "u", "usdb_pass": "p"}
            with mock.patch.object(usdbdl.subprocess, "Popen", popen), \
                    mock.patch.object(usdbdl, "WORKER", ROOT), \
                    mock.patch.object(usdbdl.Path, "exists", lambda self: True), \
                    mock.patch.object(usdbdl.library, "path", lambda v: Path(v)):
                with self.assertRaises(Stop):
                    job._run_locked()
            cmd = seen["cmd"]
            i = cmd.index("--video-url")
            self.assertEqual(cmd[i + 1], "123=https://www.youtube.com/watch?v=dQw4w9WgXcQ")
            self.assertEqual(cmd.count("--video-url"), 1)  # 456 keeps USDB's video
            usdbdl.set_own_video(123, None)
            self.assertEqual(usdbdl.own_videos(), {})


if __name__ == "__main__":
    unittest.main()
