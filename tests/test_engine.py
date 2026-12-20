"""Abgleich-Motor (manager/engine.py, docs/ABGLEICH.md): states, PS4 version check, runner with a fake app.

  python -m unittest discover tests        touches nothing of the library (store is patched)
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "manager")]
import engine  # noqa: E402
import sync  # noqa: E402


class States(unittest.TestCase):
    def test_one_state_per_cell(self):
        ok = sync.cell("yes", {"state": "built"})
        self.assertEqual(engine.state(ok, True), "ok")
        self.assertEqual(engine.state(ok, False), "remove")
        old = sync.cell("yes", {"state": "built"}, outdated="ältere Fassung")
        self.assertEqual(engine.state(old, True), "update")
        self.assertEqual(engine.state(sync.cell("no", {"state": "built"}), True), "todo")
        self.assertEqual(engine.state(sync.cell("no", {"state": "built"}), False), "off")
        self.assertEqual(engine.state(sync.cell("pending", {"state": "built"}), True), "todo")  # waits for install
        self.assertEqual(engine.state(sync.cell("pending", {"state": "built"}), False), "remove")
        self.assertEqual(engine.state(sync.cell("failed", {"state": "built"}), True), "todo")
        self.assertEqual(engine.state(sync.cell("na", {"state": "none", "why": "Duett"}), True), "cannot")

    def test_ps4_version_by_size(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.pkg"
            p.write_bytes(b"x" * 100)
            s = {"label": "130ABC0000000000", "pkg": {"file": str(p)}}
            self.assertIsNone(engine.ps4_outdated(100, s, "PS4"))
            self.assertIn("andere Fassung", engine.ps4_outdated(90, s, "PS4"))
            self.assertIsNone(engine.ps4_outdated(None, s, "PS4"))  # not read yet
            self.assertIsNone(engine.ps4_outdated(90, {**s, "label": "100XYZ0000000000"}, "PS4"))  # not ours

    def test_ps3_fingerprint(self):
        with tempfile.TemporaryDirectory() as d:
            for n, size in (("video.mp4", 10), ("preview.mp4", 5), ("melody.xml", 3)):
                (Path(d) / n).write_bytes(b"x" * size)
            fp = engine.pc_fp_ps3(Path(d))
            self.assertEqual(fp, {"video.mp4": 10, "preview.mp4": 5, "melody.xml": 3})
            self.assertIsNone(engine.outdated({"fp": fp}, fp, "PS3"))
            self.assertIn("ältere", engine.outdated({"fp": {**fp, "video.mp4": 9}}, fp, "PS3"))
            self.assertIsNone(engine.pc_fp_ps3(Path(d) / "gone"))


class FakeCtx:
    def __init__(self, cells, mode="auto"):
        self.cells, self._mode, self.ran, self.is_online, self.result = cells, mode, 0, True, None

    def rows(self, cid):
        return [{"id": i, "cells": {cid: {"s": s}}} for i, s in enumerate(self.cells)]

    def run(self, cid, rows, runner):
        self.ran += 1
        if isinstance(self.result, Exception):
            raise self.result
        self.cells = ["ok" for _ in self.cells]
        return self.result

    def online(self, cid):
        return self.is_online

    def busy(self, cid):
        return False

    def name(self, cid):
        return "Gerät"

    def mode(self, cid):
        return self._mode


class Runner(unittest.TestCase):
    def setUp(self):
        mock.patch.object(engine.threading, "Thread").start()  # no background loop: step() is called by hand
        mock.patch.object(engine.store, "log").start()
        mem = {}
        mock.patch.object(engine.store, "load", lambda n, d=None: mem.get(n, d)).start()
        mock.patch.object(engine.store, "save", mem.__setitem__).start()
        self.addCleanup(mock.patch.stopall)

    def test_auto_runs_and_is_then_done(self):
        ctx = FakeCtx(["todo", "ok", "off"])
        r = engine.Runner(ctx, "x")
        r.step()
        self.assertEqual(ctx.ran, 1)
        r.step()
        self.assertEqual(r.status["kind"], "done")

    def test_manual_waits_for_start(self):
        ctx = FakeCtx(["update"], mode="manual")
        r = engine.Runner(ctx, "x")
        r.step()
        self.assertEqual((ctx.ran, r.status["kind"]), (0, "manual"))
        r.started = True
        r.step()
        self.assertEqual(ctx.ran, 1)
        r.step()
        self.assertFalse(r.started)  # done: the next batch waits for "Starten" again

    def test_offline_paused_and_waiting(self):
        ctx = FakeCtx(["todo"])
        ctx.is_online = False
        r = engine.Runner(ctx, "x")
        r.step()
        self.assertEqual((ctx.ran, r.status["kind"]), (0, "offline"))
        ctx.is_online, r.paused = True, True
        r.step()
        self.assertEqual(r.status["kind"], "paused")
        r.paused = False
        ctx.result = {"kind": "user", "text": "auf der PS4 installieren"}
        ctx.run = lambda cid, rows, runner: ctx.result  # nothing changes on its own
        r.step()
        self.assertEqual(r.status, {"kind": "user", "text": "auf der PS4 installieren"})

    def test_error_backs_off(self):
        ctx = FakeCtx(["todo"])
        ctx.result = RuntimeError("421")
        r = engine.Runner(ctx, "x")
        with self.assertRaises(RuntimeError):
            r.step()
        r._fail("421")
        self.assertEqual(r.status["kind"], "error")
        ran = ctx.ran
        r.step()
        self.assertEqual(ctx.ran, ran)  # waits until retry_at
        r.retry_at = 0
        with self.assertRaises(RuntimeError):
            r.step()

    def test_guard_stops_repeats(self):
        r = engine.Runner(FakeCtx([]), "x")
        r.guard("write", [1, 2])
        r.guard("write", [2, 1])
        with self.assertRaises(RuntimeError):
            r.guard("write", [1, 2])
        r.guard("write", [1, 2])  # counted anew afterwards


if __name__ == "__main__":
    unittest.main()
