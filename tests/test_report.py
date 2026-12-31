"""Report location and date handling. Run: python3 -m unittest discover tests"""
import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "hindsight" / "hindsight.py"


class ReportPathTest(unittest.TestCase):
    """Runs the script itself: REPORT_DIR is resolved from the env at import."""
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.home = Path(self.dir.name)

    def run_script(self, *args, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith("HINDSIGHT_")}
        return subprocess.run([sys.executable, str(SCRIPT), "report-path", *args], cwd=self.home,
                              env={**base, "HOME": str(self.home), **env},
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)

    def assert_dir(self, r, want):
        self.assertEqual((r.returncode, r.stdout.strip()), (0, str(want / "report-2026-01-05.md")), r.stderr)
        self.assertEqual(want.stat().st_mode & 0o777, 0o700)

    def test_default_is_private_and_outside_repos(self):
        self.assert_dir(self.run_script("2026-01-05"), self.home / ".claude" / "skill-learnings" / "reports")

    def test_follows_hindsight_home(self):
        self.assert_dir(self.run_script("2026-01-05", HINDSIGHT_HOME=str(self.home / "h")),
                        self.home / "h" / "reports")

    def test_env_override(self):
        self.assert_dir(self.run_script("2026-01-05", HINDSIGHT_REPORT_DIR=str(self.home / "a" / "b")),
                        self.home / "a" / "b")

    def test_empty_override_is_not_cwd(self):
        self.assert_dir(self.run_script("2026-01-05", HINDSIGHT_REPORT_DIR="", HINDSIGHT_HOME=""),
                        self.home / ".claude" / "skill-learnings" / "reports")

    def test_no_date_prints_dir(self):
        self.assertEqual(self.run_script().stdout.strip(),
                         str(self.home / ".claude" / "skill-learnings" / "reports"))

    def test_bad_dates_are_json_errors(self):
        for bad in ("../../x", "20260101", "2026-W01-1", "2026-1-5", "2026-02-30", "2026-01-05\n",
                    "2026-01-05-label", "٢٠٢٦-٠١-٠٥", ""):
            with self.subTest(bad):
                r = self.run_script(bad)
                self.assertEqual(r.returncode, 2)
                self.assertIn("error", json.loads(r.stdout))
        self.assertEqual(list(self.home.iterdir()), [], "a rejected date still created files")


if __name__ == "__main__":
    unittest.main()
