#!/usr/bin/env python3
"""hindsight bookkeeping — the deterministic parts that must be reliable when
run unattended. Everything that requires judgment (reading transcripts,
deciding what's a learning) is the model's job. This only answers "which
transcripts are new?" and rolls the watermark.

ponytail: two ops + a watermark file. No ledger, no DB — the report is the
artifact and MEMORY.md is the durable store, so there's nothing to track here.
"""
import json, os, subprocess, sys, time
from pathlib import Path

HOME = Path(os.environ.get("HINDSIGHT_HOME", Path.home() / ".claude" / "skill-learnings"))
STATE = HOME / "state.json"
# Reports live next to the project's MEMORY.md (in a `reports/` subdir), so the
# full history stays scoped to the same project as the memory it feeds; state
# and archive stay under HOME. Override the dir with HINDSIGHT_REPORT_DIR.
DEFAULT_FIRST_RUN_DAYS = 3  # first run has no watermark; don't drown in months of history
MARK_START, MARK_END = "<!-- hindsight:start -->", "<!-- hindsight:end -->"
CAP_BYTES = 6144            # MEMORY.md loads every session; keep it ~1.5k tokens

def _state():
    return json.loads(STATE.read_text()) if STATE.exists() else {}

def _repo_root():
    """Canonical main-repo root, even from a linked worktree; cwd if not a repo.
    --git-common-dir points at the MAIN worktree's .git, whose parent is root."""
    r = subprocess.run(["git", "rev-parse", "--git-common-dir"], capture_output=True, text=True)
    if r.returncode != 0:
        return Path.cwd()
    common = Path(r.stdout.strip())
    if not common.is_absolute():
        common = Path.cwd() / common              # ".git" -> <cwd>/.git
    return common.resolve().parent

def _encode(path):
    # Claude Code encodes a project dir by replacing "/" and "." with "-".
    return str(path).replace("/", "-").replace(".", "-")

def _memory_path():
    return Path.home() / ".claude" / "projects" / _encode(_repo_root()) / "memory" / "MEMORY.md"

def _project_dirs():
    """This repo's transcript dirs: the main project dir + its <repo>.worktrees/*
    dirs (encoded as <enc>-worktrees-*). Scoping here — rather than all of
    ~/.claude/projects — keeps other projects' learnings out of this memory."""
    proj = Path.home() / ".claude" / "projects"
    enc = _encode(_repo_root())
    dirs = [proj / enc] + sorted(proj.glob(f"{enc}-worktrees-*"))
    return [d for d in dirs if d.exists()]

def cmd_new_transcripts(days=None):
    """Transcript paths for THIS project (main + worktrees) modified since the
    last scan. First run (no watermark) is bounded to the last `days` (7).
    Subagent logs are excluded — they're low-signal noise that inflates counts."""
    dirs = _project_dirs()
    if not dirs:
        return
    days = int(days or DEFAULT_FIRST_RUN_DAYS)
    floor = int(time.time()) - days * 86400            # HARD cap: never look back > `days`
    since = max(_state().get("last_scan", 0), floor)   # ...but also skip already-scanned sessions
    # Local datetime string, not "@epoch": BSD find (what launchd's minimal env
    # gets via /usr/bin/find) rejects @epoch; a date string works on BSD and GNU.
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(since))
    cmd = ["find", *map(str, dirs), "-name", "*.jsonl",
           "-not", "-path", "*/subagents/*", "-newermt", stamp]
    sys.stdout.write(subprocess.run(cmd, capture_output=True, text=True).stdout)

def cmd_memory_path():
    """MAIN repo's MEMORY.md, even from a linked worktree (a worktree's own
    memory dir is throwaway; writing there fragments learnings)."""
    print(_memory_path())

def _report_dir():
    """Reports live in a `reports/` dir beside the project's MEMORY.md, so the
    history is scoped to the same project as the memory it feeds. Override with
    HINDSIGHT_REPORT_DIR."""
    env = os.environ.get("HINDSIGHT_REPORT_DIR")
    return Path(env) if env else _memory_path().parent / "reports"

def cmd_report_path(date=None):
    """Where today's report goes: <report-dir>/report-<date>.md. Ensures the dir
    exists so the model can just Write to the printed path. Pass a date string to
    override (else caller stamps the date)."""
    d = _report_dir()
    d.mkdir(parents=True, exist_ok=True)
    print(d / f"report-{date}.md" if date else d)

def _entry_titles(path):
    """Entry title lines (the `**...**` headers) in a MEMORY-style file, with the
    leading date stripped so dedup keys on the SUBSTANCE, not the day it landed."""
    import re
    out = []
    if not Path(path).exists():
        return out
    for line in Path(path).read_text().splitlines():
        if line.startswith("**") and line.rstrip().endswith("**"):
            t = line.strip().strip("*").strip()
            t = re.sub(r"^\d{4}-\d{2}-\d{2}\s*[—-]\s*", "", t)   # drop leading date
            out.append(t.lower())
    return out

def cmd_memory_titles(mem=None):
    """Existing entry titles across MEMORY.md AND MEMORY.archive.md (date-stripped,
    lowercased), one per line. Read these before prepending so a learning already
    captured — even one already pruned to the archive — is not re-added."""
    mem = Path(mem) if mem else _memory_path()
    seen = set()
    for f in (mem, mem.parent / "MEMORY.archive.md"):
        for t in _entry_titles(f):
            if t not in seen:
                seen.add(t); print(t)

def cmd_commit_scan():
    """Roll the watermark to now — only after a successful scan, so a crash
    mid-scan re-reads rather than silently skipping sessions."""
    HOME.mkdir(parents=True, exist_ok=True)
    st = _state(); st["last_scan"] = int(time.time())
    STATE.write_text(json.dumps(st, indent=2))
    print(json.dumps(st))

def _split_entries(region):
    """Split the fenced region into entry blocks (each starts with a '**' line)."""
    blocks, cur = [], []
    for line in region.strip("\n").splitlines():
        if line.startswith("**") and cur:
            blocks.append("\n".join(cur)); cur = [line]
        else:
            cur.append(line)
    if cur:
        blocks.append("\n".join(cur))
    return [b.strip("\n") for b in blocks if b.strip()]

def _rebuild(head, blocks, tail):
    region = ("\n" + "\n\n".join(blocks) + "\n") if blocks else "\n"
    return f"{head}{MARK_START}{region}{MARK_END}{tail}"

def cmd_prune(cap=None, mem=None):
    """Keep MEMORY.md small (it loads every session). Entries are newest-first
    inside the fenced region, so archive from the BOTTOM (oldest) to
    MEMORY.archive.md until the file fits the byte cap. Only the fenced region is
    touched — the curated index pointers below MARK_END are never moved."""
    cap = int(cap or CAP_BYTES)
    mem = Path(mem) if mem else _memory_path()
    if not mem.exists():
        print(json.dumps({"skipped": "no MEMORY.md"})); return
    text = mem.read_text()
    if MARK_START not in text or MARK_END not in text:
        print(json.dumps({"skipped": "no hindsight markers — nothing to prune"})); return
    head, rest = text.split(MARK_START, 1)
    region, tail = rest.split(MARK_END, 1)
    blocks = _split_entries(region)
    archived = []
    while len(_rebuild(head, blocks, tail).encode()) > cap and len(blocks) > 1:
        archived.append(blocks.pop())          # pop oldest (bottom)
    if archived:
        arch = mem.parent / "MEMORY.archive.md"
        prev = arch.read_text() if arch.exists() else "# Archived learnings (pruned from MEMORY.md)\n"
        arch.write_text(prev.rstrip() + "\n\n" + "\n\n".join(archived) + "\n")
        mem.write_text(_rebuild(head, blocks, tail))
    print(json.dumps({"archived": len(archived), "kept": len(blocks),
                      "bytes": len(_rebuild(head, blocks, tail).encode()), "cap": cap}))

def selfcheck():
    import tempfile
    d = tempfile.mkdtemp()
    global HOME, STATE
    HOME = Path(d); STATE = HOME / "state.json"
    cmd_new_transcripts(days=1)          # must not error
    cmd_commit_scan()
    t1 = _state().get("last_scan")
    assert t1, "watermark not set"
    cmd_commit_scan()
    assert _state()["last_scan"] >= t1, "watermark went backwards"
    # prune: archive oldest, keep newest + curated pointers untouched
    mem = Path(d) / "MEMORY.md"
    entries = "\n\n".join(f"**2026-07-0{i} — T{i}**\n- Observation: obs {i}\n- Action: act {i}\n- Confidence: low"
                          for i in range(1, 6))          # 5 entries, newest (T5) first would be prepend order; here T1..T5
    mem.write_text(f"# Memory Index\n{MARK_START}\n{entries}\n{MARK_END}\n- [Curated](x.md) — keep me\n")
    cmd_prune(cap=400, mem=str(mem))
    out = mem.read_text()
    archive = (Path(d) / "MEMORY.archive.md").read_text()
    assert "- [Curated](x.md)" in out, "curated pointer was clobbered"
    assert "**2026-07-01 — T1**" in out, "newest (top) entry was wrongly evicted"
    assert "**2026-07-05 — T5**" in archive, "oldest (bottom) entry not archived"
    assert "T5" not in out, "archived entry still in MEMORY.md"
    assert len(out.encode()) <= 500, "prune did not shrink file"
    # dedup helper: date-stripped, lowercased titles from MEMORY + archive
    titles = _entry_titles(mem)                    # mem still has the kept (top) entries
    assert all(not t[:4].isdigit() for t in titles), "date not stripped from title"
    assert "t1" in titles, "kept entry title not surfaced"
    assert titles == [t.lower() for t in titles], "titles not lowercased"
    print("selfcheck ok")

if __name__ == "__main__":
    a = sys.argv[1:]
    if not a:
        sys.exit("usage: hindsight.py {new-transcripts [days]|"
                 "memory-path|memory-titles|report-path [date]|"
                 "prune [cap_bytes]|commit-scan|selfcheck}")
    if a[0] == "new-transcripts": cmd_new_transcripts(a[1] if len(a) > 1 else None)
    elif a[0] == "memory-path": cmd_memory_path()
    elif a[0] == "memory-titles": cmd_memory_titles()
    elif a[0] == "report-path": cmd_report_path(a[1] if len(a) > 1 else None)
    elif a[0] == "prune": cmd_prune(a[1] if len(a) > 1 else None)
    elif a[0] == "commit-scan": cmd_commit_scan()
    elif a[0] == "selfcheck": selfcheck()
    else: sys.exit(f"unknown: {a[0]}")
