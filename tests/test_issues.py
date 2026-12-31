"""Issue filing: redaction, visibility gate, body source. Run: python3 -m unittest discover tests"""
import contextlib, io, json, os, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "hindsight"))
import hindsight as h

# Fake secrets are concatenated so no scanner mistakes this file for a leak.
R = "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5"
SHA = "3399af3c0ffee1234567890abcdef1234567890a"
UUID = "0f8fad5b-d9cb-469f-" + "a165-70867728950e"
PEM = "-----BEGIN RSA " + "PRIVATE KEY-----"


class RedactTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(Path, "home", return_value=Path("/Users/someone")); p.start(); self.addCleanup(p.stop)

    def check(self, text, *secrets):
        with self.subTest(text):
            out, n = h._redact(text)
            for s in secrets:
                self.assertNotIn(s, out)
            self.assertGreater(n, 0)
            self.assertEqual(h._redact(out), (out, 0), "not idempotent")
            return out

    def test_tokens(self):
        for tok in ("gh" + "p_" + R, "gh" + "s_" + R, "github" + "_pat_" + R, "AK" + "IA" + "ABCDEFGHIJ234567",
                    "sk-" + "ant-api03-" + R + "_-x", "sk-" + "proj-" + R, "sk-" + R, "xo" + "xb-123456-" + R,
                    "xa" + "pp-1-" + R, "AI" + "za" + R, "ya" + "29." + R, "np" + "m_" + R,
                    "ey" + "J" + R + ".ey" + "J" + R + "." + R, "sk" + "_live_" + R,
                    "hooks.slack.com/" + "services/T0/B0/" + R,
                    "S" + "G." + R + "." + R, "hv" + "s." + R, "dckr" + "_pat_" + R, "dop" + "_v1_" + R, "shp" + "at_" + R,
                    "ATA" + "TT3x" + R, "lin" + "_api_" + R, "nt" + "n_" + R, "sb" + "p_" + R, "sntr" + "ys_" + R,
                    "tsk" + "ey-auth-" + R, "AGE-SECRET" + "-KEY-1" + R.upper()):
            for wrap in ("saw %s in the log", "`%s`", '{"out": "line\\n%s\\n"}', "x%%3D%s", "(%s)"):
                self.check(wrap % tok, tok, R)

    def test_headers_urls_and_keys(self):
        self.check('curl -H "Authorization: Bearer ' + R + '" url', R)
        self.check("Authorization: Basic " + "dXNlcjpwYXNz", "dXNl")
        self.check('{"authorization": "tok ' + R + '"}', R)
        self.check("used Bearer " + R, R)
        self.check("Cookie: sid=abc; other=def", "abc", "def")
        self.check("postgres://admin:" + "p@ss/w@db.example/x", "p@ss", "admin")
        self.check("redis://:" + "hunter2@host:6379", "hunter2")
        self.check("https://" + R + "@github.com/o/r", R)
        self.assertEqual(self.check("a\n" + PEM + "\nMIIabc\n" + PEM.replace("BEGIN", "END") + "\nb", "MIIabc"),
                         "a\n[REDACTED]\nb")
        self.check("quote: " + PEM + "\\nMIIabc\\nMIIdef", "MIIabc", "MIIdef")

    def test_assignments(self):
        for t in ("PASSWORD=hunter2", "export DB_PASS=hunter2", "password: hunter2", "**Password:** hunter2",
                  '"password": "hunter2"', '{\\"password\\": \\"hunter2 x\\"}', "'api_key': 'hunter2'",
                  'token = "hunter2"', 'token: str = "hunter2"', "OPENAI_KEY=hunter2", "aws_secret_access_key = hunter2",
                  "//registry.npmjs.org/:_authToken=hunter2", "mysql --password hunter2", "cli --token=hunter2",
                  "https://x.dev/?key=1&token=hunter2", "secret password=hunter2", "Credentials: password: hunter2",
                  'password="a\\"hunter2"', 'password: "cut hunter2', "`token`: `hunter2`", "client_secret => 'hunter2'",
                  '"accessToken":"hunter2"', "db.password=hunter2", "PASSWORD=a,hunter2", "API key: hunter2", "the password is hunter2", "<password>hunter2</password>", "max_tokens=5 token=hunter2"):
            self.check(t, "hunter2")
        for t in ("API key `%s`", "the API key (%s) was", "token `%s` was printed", "| `API_KEY` | `%s` |",
                  "aws configure set aws_secret_access_key %s", "OPENAI_API_KEY\n%s"):
            self.check(t % R, R)
        for t in ("password `hunter2x`", "| password | hunter2x |", "password:\nhunter2x", "Password: |\n  hunter2x\n",
                  "curl -u admin:hunter2x https://h", "sshpass -p hunter2x ssh h", "mysql -uroot -phunter2x"):
            self.check(t, "hunter2x")
        self.check("db:\n  password: correcthorse\n", "correcthorse")
        self.assertEqual(h._redact('"token": "abc", "user": "bob"'), ('"token": "[REDACTED]", "user": "bob"', 1))

    def test_personal_data(self):
        self.assertEqual(self.check("cat /Users/someone/Code/x"), "cat ~/Code/x")
        self.assertEqual(self.check('"\\n/Users/other/x"'), '"\\n~/x"')
        self.assertEqual(self.check("vscode-remote/Users/someone/x"), "vscode-remote~/x")
        self.assertEqual(self.check("file:///Users/other/x"), "file://~/x")
        self.assertEqual(self.check("in /home/bob/x"), "in ~/x")
        self.assertEqual(self.check("~/.claude/projects/-Users-someone-Code-x"), "~/.claude/projects/~-Code-x")
        self.check("C:\\Users\\bob\\x", "bob")
        self.check("mail a.person+tag@mail.example.com now", "person", "example")
        self.check("session " + UUID + ".jsonl", UUID)
        self.check("session " + UUID.upper(), UUID.upper())

    def test_ordinary_text_is_untouched(self):
        for t in ("Fixed in " + SHA + " (3399af3).",
                  "See https://github.com/o/r/blob/" + SHA + "/src/token.py#L10-L20 and https://github.com/o/r/pull/7",
                  "git@github.com:o/r.git, https://localhost:8080/a/@scope/pkg, actions/checkout@v4, icon@2x.png",
                  "Token usage was high: 120k tokens. max_tokens: 4096, tokens=1200, pass: 12, fail: 0",
                  "Token: refresh it before each run. The password is read from the keychain.",
                  "auth/token.py:42 calls the tokenizer: fast path", "export TOKEN=$TOKEN", "token = None",
                  "Use bearer authentication; the task-management-Something skill", "keyboard: qwerty, cache_key: abc",
                  "GET https://example.com/home/page", "the --token flag", "The token is read-only, the secret is in the vault", "https://x.dev/<token>/foo",
                  "", "2026-07-01 09:30:00",
                  'token = os.environ["GITHUB_TOKEN"]', "const token = await getToken();", "`token = get_token()`",
                  "GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}", "password=args.password", "password: string;",
                  "secrets: inherit", "Authorization: header is missing", "https://example.com/Users/list",
                  "| tokens | 12000 |", "Rotate the token:\n1. Open settings"):
            with self.subTest(t):
                self.assertEqual(h._redact(t), (t, 0))

    def test_large_input_is_fast(self):
        start = time.time()
        for unit in ("a", "a.", "\\", "token", "key=", "sk-", "eyJ", "http://a:", "a@", "-", '"password": "', "cookie: a", " ",
                     "://", "://a", "://a:", "://a:b/", "cookie:", "token ", "token|", "token: a ", "curl ", "mysql -"):
            h._redact(unit * (60000 // len(unit)))
        self.assertLess(time.time() - start, 3)


class GhIssueTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(); self.addCleanup(self.dir.cleanup)
        self.home = Path(self.dir.name)
        self.drafts = self.home / "drafts"; self.drafts.mkdir()
        self.body = self.drafts / "b.md"; self.body.write_text("plain")
        self.calls, self.fail, self.existing = [], set(), []
        self.vis = {"https://github.com/o/src": "PRIVATE", "o/pub": "PUBLIC", "o/priv": "PRIVATE", "o/int": "INTERNAL"}
        self.remotes = "origin\thttps://github.com/o/src (fetch)\norigin\thttps://github.com/o/src (push)\n"
        self.stderr = ""
        for t, name, val in ((h, "HOME", self.home), (h.shutil, "which", lambda _: "/bin/gh"),
                             (h.subprocess, "run", self.run_cmd)):
            p = mock.patch.object(t, name, val); p.start(); self.addCleanup(p.stop)

    def run_cmd(self, cmd, **_):
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, self.remotes, "")
        assert cmd[0] == "gh"
        self.calls.append(cmd[1:])
        op = " ".join(cmd[1:3])
        rc, out = 0, ""
        if op == "repo view":
            name = cmd[-1] if "--" in cmd else "https://github.com/o/src"
            rc = 0 if name in self.vis else 1
            slug = name.replace("https://github.com/", "")
            out = json.dumps({"nameWithOwner": slug, "url": "https://github.com/" + slug, "visibility": self.vis.get(name)})
        elif op == "issue list":
            out = json.dumps(self.existing)
        elif op == "issue create":
            out = "https://github.com/o/x/issues/7"
        if op in self.fail:
            rc = 1
        return subprocess.CompletedProcess(cmd, rc, out if rc == 0 else "", self.stderr if rc else "")

    def gh(self, *args, body=None):
        out = io.StringIO()
        argv = ["gh-issue", "--title", "t", "--body-file", str(self.body if body is None else body), *args]
        with contextlib.redirect_stdout(out):
            h.main(argv)
        return json.loads(out.getvalue())

    def writes(self):
        return [c for c in self.calls if c[1] == "create"]

    def test_preview_is_redacted_and_writes_nothing(self):
        self.body.write_text("PASSWORD=hunter2 a@example.com")
        r = self.gh("--title", "leak a@example.com")
        self.assertEqual((r["draft"], r["visibility"], r["redacted"]), (True, "PRIVATE", 3))
        self.assertEqual((r["title"], r["body"]), ("[hindsight] leak [REDACTED]", "PASSWORD=[REDACTED] [REDACTED]"))
        self.assertNotIn("needs_allow_public", r)
        self.assertEqual(self.writes(), [])
        self.assertNotIn("example.com", json.dumps(self.calls), "raw title reached gh")

    def test_title_is_redacted_after_collapsing(self):
        title = self.gh("--title", "leak password:\nhunter2x")["title"]
        self.assertEqual(title, "[hindsight] leak password: [REDACTED]")
        self.assertEqual(self.gh("--title", title)["title"], title)

    def test_filed_text_is_redacted(self):
        self.body.write_text("PASSWORD=hunter2")
        self.assertEqual(self.gh("--yes")["number"], 7)
        create = [c for c in self.writes() if c[0] == "issue"][0]
        self.assertEqual(create[create.index("--body") + 1], "PASSWORD=[REDACTED]")
        self.assertEqual(create[-2:], ["-R", "https://github.com/o/src"], "must write to the repo that was checked")

    def test_existing_label_is_not_overwritten(self):
        self.fail.add("label create")                         # gh fails when the label exists
        self.assertEqual(self.gh("--yes")["number"], 7)
        label, issue = self.writes()
        self.assertNotIn("--force", label)
        self.assertIn("--label", issue)

    def test_more_visible_target_needs_allow_public(self):
        for repo in ("o/pub", "o/int"):
            self.calls.clear()
            self.assertTrue(self.gh("--repo", repo)["needs_allow_public"])
            self.assertTrue(self.gh("--repo", repo, "--allow-public")["draft"])
            self.assertIn("blocked", self.gh("--repo", repo, "--yes"))
            self.assertEqual(self.writes(), [])
            self.assertEqual(self.gh("--repo", repo, "--yes", "--allow-public")["number"], 7)

    def test_same_or_less_visible_target_files(self):
        self.vis["https://github.com/o/src"] = "PUBLIC"
        for repo in ("o/pub", "o/int", "o/priv"):
            self.assertEqual(self.gh("--repo", repo, "--yes")["number"], 7)

    def test_unknown_visibility_fails_closed(self):
        self.vis["o/pub"] = None                              # unknown target -> PUBLIC
        self.assertIn("blocked", self.gh("--repo", "o/pub", "--yes"))
        self.vis["o/pub"] = "PUBLIC"
        for remotes in ("", "origin\tgit@alias:o/src.git (fetch)\n",
                        "origin\thttps://github.com/o/pub (fetch)\nmirror\thttps://github.com/o/gone (fetch)\n"):
            self.remotes = remotes                            # unknown source -> PRIVATE
            self.assertIn("blocked", self.gh("--repo", "o/pub", "--yes"))
        self.assertEqual(self.writes(), [])

    def test_private_fork_does_not_inherit_upstream_visibility(self):
        self.vis.update({"https://github.com/o/src": "PUBLIC", "https://github.com/o/fork": "PRIVATE"})
        self.remotes = "origin\thttps://x:" + "pw@github.com/o/fork (fetch)\nupstream\thttps://github.com/o/src (fetch)\n"
        self.assertIn("blocked", self.gh("--yes"))
        self.assertNotIn("pw@", json.dumps(self.calls))

    def test_failed_lookups_file_nothing(self):
        for op in ("repo view", "issue list"):
            self.fail = {op}
            self.assertIn("error", self.gh("--yes"))
        self.assertEqual(self.writes(), [])

    def test_existing_issue_is_reused(self):
        self.existing = [{"number": 3, "title": "[hindsight] t"}]
        self.assertEqual(self.gh("--yes")["number"], 3)
        self.assertEqual(self.writes(), [])

    def test_gh_error_is_redacted(self):
        self.fail, self.stderr = {"issue create"}, "bad PASSWORD=hunter2"
        self.assertEqual(self.gh("--yes")["error"], "bad PASSWORD=[REDACTED]")

    def test_body_file_only_from_drafts(self):
        outside = self.home / "outside.md"; outside.write_text("private")
        link = self.drafts / "link.md"; link.symlink_to(outside)
        loop = self.drafts / "loop"; loop.symlink_to(loop)
        binary = self.drafts / "bin"; binary.write_bytes(b"\xff\xfe")
        for bad in (outside, link, loop, binary, self.drafts, self.drafts / "missing",
                    self.drafts / ".." / "outside.md", "/etc/hosts"):
            with self.subTest(bad):
                r = self.gh("--yes", body=bad)
                self.assertIn("error", r); self.assertNotIn("body", r)
        self.assertEqual(self.calls, [])
        with mock.patch.object(sys, "stdin", io.StringIO("piped")):
            self.assertEqual(self.gh(body="-")["body"], "piped")


if __name__ == "__main__":
    unittest.main()
