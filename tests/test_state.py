"""State durability and argument handling. Run: python3 -m unittest discover tests"""
import contextlib, io, json, multiprocessing, os, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "hindsight"))
import hindsight as h


def _bump(home, i):
    h.HOME, h.STATE = Path(home), Path(home) / "state.json"
    read = h._state
    def slow_read():                            # widen the read-write window the lock must cover
        st = read(); time.sleep(0.05); return st
    h._state = slow_read
    with contextlib.redirect_stdout(io.StringIO()):
        h.cmd_candidate("k", [f"s{i}"])


class StateTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.home = Path(self.dir.name)
        for name, val in (("HOME", self.home), ("STATE", self.home / "state.json")):
            p = mock.patch.object(h, name, val); p.start(); self.addCleanup(p.stop)

    def test_failed_write_keeps_old_content(self):
        f = self.home / "f"; f.write_text("old")
        with mock.patch.object(os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                h._write_atomic(f, "new")
        self.assertEqual(f.read_text(), "old")
        self.assertEqual([p.name for p in self.home.iterdir()], ["f"], "temp file left behind")

    def test_corrupt_state_is_empty_and_kept(self):
        for bad in ('{"scans": {', "[]"):
            h.STATE.write_text(bad)
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(h._state(), {})
            self.assertIn("warning", err.getvalue())
            self.assertEqual((self.home / "state.json.corrupt").read_text(), bad)

    def test_concurrent_updates_all_land(self):
        ctx = multiprocessing.get_context("spawn")
        ps = [ctx.Process(target=_bump, args=(str(self.home), i)) for i in range(8)]
        for p in ps: p.start()
        for p in ps: p.join()
        self.assertEqual(len(h._state()["skill_candidates"]["k"]["sessions"]), 8)


class ArgsTest(unittest.TestCase):
    def test_bad_args_print_json_error(self):
        for argv in (["candidate", "--key"], ["gh-issue", "--title"], ["gh-issue", "--title", " "],
                     ["candidate", "--key", ""], ["new-transcripts", "abc"],
                     ["prune", "-1"], ["list-projects", "0"], ["nope"], []):
            with self.subTest(argv), contextlib.redirect_stdout(io.StringIO()) as out:
                with self.assertRaises(SystemExit) as e:
                    h.main(argv)
                self.assertEqual(e.exception.code, 2)
                self.assertIn("error", json.loads(out.getvalue()))

    def test_os_error_is_json(self):
        with tempfile.NamedTemporaryFile() as f, mock.patch.object(h, "HOME", Path(f.name)), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(SystemExit) as e:
                h.main(["candidate", "--key", "k"])
        self.assertEqual(e.exception.code, 1)
        self.assertIn("error", json.loads(out.getvalue()))


if __name__ == "__main__":
    unittest.main()
