"""MEMORY.md pruning and dedup titles. Run: python3 -m unittest discover tests"""
import contextlib, io, json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "hindsight"))
import hindsight as h

NEW = "**2026-07-03 — Newest**\n- Observation: a\n\n**Note:** kept bold line\n\n\n**Why**\n- Action: b"
MID = "**2026-07-02 – Middle**\n**Note:** middle note\n- Action: c"
OLD = "**2026-07-01 - Oldest**\n- Action: d\n\n**Why**\nbecause"


class MemoryTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.mem = Path(d.name) / "MEMORY.md"
        self.arch = Path(d.name) / "MEMORY.archive.md"

    def write(self, region, tail="\n- [Curated](x.md)\n"):
        self.mem.write_text(f"# Index\n{h.MARK_START}{region}{h.MARK_END}{tail}", encoding="utf-8")

    def run_cmd(self, fn, **kw):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            fn(mem=str(self.mem), **kw)
        return out.getvalue()

    def prune(self, cap):
        return json.loads(self.run_cmd(h.cmd_prune, cap=cap))

    def titles(self):
        return self.run_cmd(h.cmd_memory_titles).splitlines()

    def test_prune_moves_whole_entries_and_leaves_the_rest_unchanged(self):
        self.write(f"\nIntro text\n**Not an entry**\n\n{NEW}\n\n{MID}\n\n{OLD}\n")
        r = self.prune(1)
        self.assertEqual((r["archived"], r["kept"]), (2, 1))
        out = self.mem.read_text(encoding="utf-8")
        self.assertEqual(out, f"# Index\n{h.MARK_START}\nIntro text\n**Not an entry**\n\n{NEW}\n"
                              f"{h.MARK_END}\n- [Curated](x.md)\n")
        self.assertEqual(r["bytes"], len(out.encode()))
        self.assertEqual(self.arch.read_text(encoding="utf-8"),
                         f"# Archived learnings (pruned from MEMORY.md)\n\n{OLD}\n\n{MID}\n")

    def test_later_prune_appends_to_the_archive(self):
        self.write(f"\n{MID}\n\n{OLD}\n")
        self.prune(1)
        self.write(f"\n{NEW}\n\n{MID}\n")
        self.prune(1)
        self.assertTrue(self.arch.read_text(encoding="utf-8").endswith(f"\n\n{OLD}\n\n{MID}\n"))

    def test_prune_under_cap_or_without_entries_writes_nothing(self):
        for region, cap in ((f"\n\n{NEW}\n\n\n\n{OLD}\n\n", 10**6), ("\n**Undated**\n- x\n", 1), ("", 1)):
            self.write(region)
            before = self.mem.read_bytes()
            self.assertEqual(self.prune(cap)["archived"], 0)
            self.assertEqual(self.mem.read_bytes(), before)
            self.assertFalse(self.arch.exists())

    def test_prune_keeps_crlf(self):
        text = f"{h.MARK_START}\n{NEW}\n\n{OLD}\n{h.MARK_END}\ntail\n".replace("\n", "\r\n")
        self.mem.write_bytes(text.encode())
        self.assertEqual(self.prune(1)["archived"], 1)
        self.assertIn(NEW.replace("\n", "\r\n").encode(), self.mem.read_bytes())

    def test_missing_or_reversed_markers_are_skipped(self):
        for text in ("no markers", h.MARK_START, h.MARK_END, f"{h.MARK_END}\n{NEW}\n{h.MARK_START}\n"):
            self.mem.write_text(text, encoding="utf-8")
            self.assertEqual(self.prune(1), {"skipped": "no hindsight markers — nothing to prune"})
            self.assertEqual(self.mem.read_text(encoding="utf-8"), text)

    def test_titles_are_entry_headers_and_pointers(self):
        self.write(f"\n{NEW}\n**2026-07-01 — not** a header **here**\n",
                   "\n- [Use [x] Flag](a.md) — hook\n- [Site](https://example.com)\n")
        self.arch.write_text(f"{MID}\n\n{OLD}\n", encoding="utf-8")
        self.assertEqual(self.titles(), ["newest", "middle", "oldest", "use [x] flag"])

    def test_titles_include_memory_file_frontmatter(self):
        cases = {
            "name: plain-name\ndescription: Fixes a: b, PR #12\nmetadata:\n  name: nested": ["plain-name", "fixes a: b, pr #12"],
            'name: "Say \\"hi\\" \\u2014 ok"  # note\ndescription: \'it\'\'s\'': ['say "hi" — ok', "it's"],
            "description: >-\n  Folded over\n  two lines\n\n  and a gap\nname: after": ["after", "folded over two lines and a gap"],
            "name: |\n  Literal\ndescription: plain\n  continued": ["literal", "plain continued"],
            'description: "quoted\n  across lines"': ["quoted across lines"],
            'description: "Quoted" then more': ['"quoted" then more'],
            "name:\ndescription: ''": [],
        }
        for fm, want in cases.items():
            with self.subTest(fm):
                (self.mem.parent / "fact.md").write_text(f"---\n{fm}\n---\nname: body\n", encoding="utf-8")
                self.assertEqual(self.titles(), want)     # also: works with no MEMORY.md

    def test_files_without_closed_frontmatter_add_nothing(self):
        for text in ("", "name: x\n", "---\nname: x\n"):
            (self.mem.parent / "fact.md").write_text(text, encoding="utf-8")
            self.assertEqual(self.titles(), [])

    def test_header_title_may_hold_stars_in_backticks(self):
        self.write(f"\n**2026-07-04 — Forward `**kwargs`**\n- x\n\n{MID}\n"
                   "**2026-07-01 — not** a header **here**\n")
        self.assertEqual(self.titles(), ["forward `**kwargs`", "middle", "curated"])
        self.assertEqual(self.prune(1)["archived"], 1)

    def test_titles_print_under_a_non_utf8_locale(self):
        home = self.mem.parent.resolve()
        mem = home / ".claude" / "projects" / h._encode(home) / "memory" / "MEMORY.md"
        mem.parent.mkdir(parents=True)
        mem.write_text("**2026-07-01 — A → B**\n", encoding="utf-8")
        r = subprocess.run([sys.executable, h.__file__, "memory-titles"], cwd=home, stdout=subprocess.PIPE,
                           env={**os.environ, "HOME": str(home), "PYTHONIOENCODING": "latin-1"})
        self.assertEqual((r.returncode, r.stdout.decode("utf-8")), (0, "a → b\n"))


if __name__ == "__main__":
    unittest.main()
