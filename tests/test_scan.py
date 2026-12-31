"""Transcript discovery and the scan watermark. Run: python3 -m unittest discover tests"""
import contextlib, io, json, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "hindsight"))
import hindsight as h

DAY = 86400


class ScanTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.user = Path(tmp.name).resolve()
        self.home = self.user / "state"
        self.repo = self.user / "my_app v1.0"
        self.repo.mkdir()
        self.proj = self.user / ".claude" / "projects"
        self.proj.mkdir(parents=True)
        self.enc = h._encode(self.repo)
        self.key = str(self.repo)
        for p in (mock.patch.object(h, "HOME", self.home),
                  mock.patch.object(h, "STATE", self.home / "state.json"),
                  mock.patch.object(h, "_repo_root", lambda: self.repo),
                  mock.patch.object(h.Path, "home", lambda: self.user)):
            p.start(); self.addCleanup(p.stop)

    def transcript(self, folder, name="s.jsonl", age=60, cwd=None):
        t = self.proj / folder / name
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(json.dumps({"cwd": str(cwd or self.repo)}) + "\n")
        os.utime(t, (time.time() - age,) * 2)
        return str(t)

    def run_cmd(self, *argv):
        """(exit code, stdout, stderr)"""
        out, err, rc = io.StringIO(), io.StringIO(), 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                h.main(list(argv))
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue(), err.getvalue()

    def scan(self, *argv):
        rc, out, err = self.run_cmd("new-transcripts", *argv)
        self.assertEqual(rc, 0, err)
        return out.splitlines(), err

    def commit(self):
        self.assertEqual(self.run_cmd("commit-scan")[0], 0)

    def set_watermark(self, age):
        self.home.mkdir(exist_ok=True)
        h.STATE.write_text(json.dumps({"scans": {self.key: int(time.time()) - age}}))

    def test_encode_replaces_every_non_alphanumeric(self):
        self.assertEqual(h._encode("/a/my_app v1.0"), "-a-my-app-v1-0")

    def test_scope_is_main_and_both_worktree_kinds(self):
        want = [self.transcript(self.enc), self.transcript(self.enc + "-worktrees-a"),
                self.transcript(self.enc + "--claude-worktrees-b")]
        self.transcript(self.enc + "-other")                    # repo sharing the name prefix
        self.transcript(self.enc, "s/subagents/agent.jsonl")
        self.assertCountEqual(self.scan()[0], want)

    def test_transcript_written_during_the_run_is_seen_next_time(self):
        now = int(time.time())
        clock = [now]
        a, b = self.transcript(self.enc, "a.jsonl"), self.transcript(self.enc, "b.jsonl")
        real = h._transcripts
        def slow_listing(*args):
            yield from real(*args)
            os.utime(a, (now + 30,) * 2)                        # appended after it was listed
            clock[0] = now + 60
        with mock.patch.object(h.time, "time", lambda: clock[0]):
            with mock.patch.object(h, "_transcripts", slow_listing):
                self.assertCountEqual(self.scan()[0], [a, b])
            self.assertEqual(h._state()["pending_scans"][self.key], now)
            self.commit()
            self.assertEqual(self.scan()[0], [a])

    def test_commit_uses_start_time_and_never_goes_back(self):
        self.scan()                                             # no transcript dirs: still pending
        start = h._state()["pending_scans"][self.key]
        self.commit()
        st = h._state()
        self.assertEqual((st["scans"][self.key], st["pending_scans"]), (start, {}))
        st["pending_scans"][self.key] = start - 100
        h.STATE.write_text(json.dumps(st))
        self.commit()
        self.assertEqual(h._state()["scans"][self.key], start)

    def test_future_watermark_is_ignored_and_replaced(self):
        self.set_watermark(-30 * DAY)
        t = self.transcript(self.enc)
        got, err = self.scan()
        self.assertEqual(got, [t])
        self.assertIn("future", err)
        self.commit()
        self.assertLessEqual(h._state()["scans"][self.key], time.time())

    def test_legacy_global_watermark_is_ignored(self):
        self.home.mkdir()
        h.STATE.write_text(json.dumps({"last_scan": int(time.time())}))
        t = self.transcript(self.enc, age=DAY)
        self.assertEqual(self.scan(), ([t], ""))

    def test_commit_without_pending_scan_changes_nothing(self):
        self.set_watermark(DAY)
        before = h.STATE.read_text()
        rc, out, _ = self.run_cmd("commit-scan")
        self.assertEqual(rc, 1)
        self.assertIn("error", json.loads(out))
        self.assertEqual(h.STATE.read_text(), before)

    @unittest.skipIf(os.geteuid() == 0, "root ignores permissions")
    def test_listing_error_drops_the_pending_scan(self):
        self.transcript(self.enc)
        locked = self.proj / (self.enc + "-worktrees-a"); locked.mkdir()
        for path in (locked, self.proj):
            with self.subTest(path.name):
                self.scan()                                     # leaves a stale pending scan
                path.chmod(0)
                try:
                    rc, out, err = self.run_cmd("new-transcripts")
                finally:
                    path.chmod(0o755)
                self.assertEqual((rc, out), (1, ""))
                self.assertIn("error", err)
                self.assertEqual(self.run_cmd("commit-scan")[0], 1)

    def test_vanished_file_is_not_an_error(self):
        keep = self.transcript(self.enc, "keep.jsonl")
        (self.proj / self.enc / "gone.jsonl").symlink_to(self.user / "missing")  # stat -> ENOENT
        self.assertEqual(self.scan()[0], [keep])
        self.assertEqual(self.run_cmd("list-projects")[0], 0)

    def test_gap_beyond_the_window_is_reported(self):
        self.set_watermark(10 * DAY)
        new = self.transcript(self.enc, "new.jsonl")
        gap = [self.transcript(self.enc, f"gap{i}.jsonl", age=(5 + i) * DAY) for i in range(2)]
        self.transcript(self.enc, "scanned.jsonl", age=20 * DAY)
        got, err = self.scan()
        self.assertEqual(got, [new])
        self.assertIn("2 unscanned", err)
        self.assertIn("new-transcripts 11", err)
        got, err = self.scan("11")
        self.assertCountEqual(got, [new] + gap)
        self.assertEqual(err, "")

    def test_first_run_is_bounded_without_a_warning(self):
        self.transcript(self.enc, age=10 * DAY)
        self.assertEqual(self.scan(), ([], ""))

    def git_init(self, path):
        subprocess.run(["git", "init", "-q", str(path)], check=True)

    def test_list_projects_includes_unscanned_gap_of_scanned_repos_only(self):
        other = self.user / "other"
        for r in (self.repo, other):
            self.git_init(r)
        self.set_watermark(10 * DAY)
        for i in range(3):
            self.transcript(self.enc, f"{i}.jsonl", age=5 * DAY)
        self.transcript("other", age=5 * DAY, cwd=other)        # no watermark: window only
        with mock.patch.object(h, "_root_of", side_effect=h._root_of) as root_of:
            self.assertEqual(self.run_cmd("list-projects")[1].splitlines(), [str(self.repo)])
        self.assertEqual(root_of.call_count, 2, "git should run once per cwd")
        self.set_watermark(4 * DAY)                             # already scanned
        self.assertEqual(self.run_cmd("list-projects")[1], "")

    def test_list_projects_maps_deleted_worktrees_to_their_repo(self):
        self.git_init(self.repo)
        for gone in (f"{self.repo}/.claude/worktrees/x", f"{self.repo}.worktrees/x"):
            with self.subTest(gone):
                self.transcript("p", cwd=gone)
                self.assertEqual(self.run_cmd("list-projects")[1].splitlines(), [str(self.repo)])
        for gone in (f"{self.repo}/sub", f"{self.user}/gone.worktrees/x", "/.worktrees/x"):
            with self.subTest(gone):
                self.transcript("p", cwd=gone)
                self.assertEqual(self.run_cmd("list-projects")[1], "")

    def test_list_projects_survives_bad_lines(self):
        self.git_init(self.repo)
        t = Path(self.transcript(self.enc))
        t.write_bytes(b'{bad\n[1]\n\xff\n' + t.read_bytes())
        self.assertEqual(self.run_cmd("list-projects")[1].splitlines(), [str(self.repo)])

    @unittest.skipIf(os.geteuid() == 0, "root ignores permissions")
    def test_list_projects_warns_about_unreadable_transcripts(self):
        os.chmod(self.transcript(self.enc), 0)
        rc, out, err = self.run_cmd("list-projects")
        self.assertEqual((rc, out), (0, ""))
        self.assertIn("warning", err)

    def test_list_projects(self):
        self.git_init(self.repo)
        self.transcript(self.enc)
        self.transcript(self.enc + "-worktrees-a")
        self.transcript("old", age=10 * DAY, cwd=self.user)
        self.assertEqual(self.run_cmd("list-projects")[1].splitlines(), [str(self.repo)])


if __name__ == "__main__":
    unittest.main()
