#!/usr/bin/env python3
"""hindsight bookkeeping — the deterministic parts that must be reliable when
run unattended. Everything that requires judgment (reading transcripts,
deciding what's a learning) is the model's job. This only answers "which
transcripts are new?" and rolls the watermark.

ponytail: two ops + a watermark file. No ledger, no DB — the report is the
artifact and MEMORY.md is the durable store, so there's nothing to track here.
"""
import json, os, shutil, subprocess, sys, time
from pathlib import Path

HOME = Path(os.environ.get("HINDSIGHT_HOME", Path.home() / ".claude" / "skill-learnings"))
STATE = HOME / "state.json"
# Reports live in the agent-os entries dir; state/archive stay under HOME.
REPORT_DIR = Path(os.environ.get("HINDSIGHT_REPORT_DIR", Path.home() / "Code" / "agent-os" / "entries"))
DEFAULT_FIRST_RUN_DAYS = 3  # first run has no watermark; don't drown in months of history
# Suggesting a new skill OR a skill change is cheap to over-do and annoying to
# get wrong, so both Potential Skills and Skill Improvements must recur across
# many sessions AND persist over several days before earning an issue. Only Script
# Extractions (one concrete deterministic step) skip this gate.
MIN_CANDIDATE_SESSIONS = 3   # distinct sessions the pattern showed up in
MIN_CANDIDATE_SPAN_DAYS = 3  # elapsed time since hindsight first noticed it
CANDIDATE_STALE_DAYS = 45    # drop unfiled candidates that stop recurring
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

def _watermark_key():
    """Namespace the scan watermark by repo root, so the nightly cross-project
    run keeps an independent last-scanned timestamp per repo."""
    return str(_repo_root())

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
    st = _state()
    # Per-repo watermark: the nightly cross-project run scans several repos in
    # sequence, so a single shared watermark would let the first repo's fresh
    # commit-scan mask older transcripts in every repo scanned after it. Fall
    # back to the legacy global `last_scan` for state files written before this.
    prev = st.get("scans", {}).get(_watermark_key(), st.get("last_scan", 0))
    since = max(prev, floor)                            # ...but also skip already-scanned sessions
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

def cmd_candidate(argv):
    """Longevity gate for the two *suggestion* categories — **Potential Skills**
    (propose a NEW skill) and **Skill Improvements** (change an existing skill).
    Both are cheap to over-suggest and annoying to get wrong, so neither earns a
    GitHub issue until the pattern has recurred across MIN_CANDIDATE_SESSIONS
    distinct sessions AND persisted MIN_CANDIDATE_SPAN_DAYS. (Script Extractions
    point at one concrete deterministic step and skip this gate.)

    Usage:
      candidate --key <slug> [--session <id>]...   record sighting(s)
      candidate --key <slug> --filed               mark it filed (stop prompting)

    `--key` is a stable slug the model picks — namespace it by kind so the two
    categories never collide: `skill:<name>` for a proposed skill,
    `improve:<skill>` for an improvement (e.g. `skill:domain-availability`,
    `improve:ads-audit`). The same idea must reuse the same key across runs for
    counts to accrue. Prints JSON with {sessions, span_days, ready, filed}. Only
    file the issue when `ready` is true. Span is measured from first-noticed, so a
    brand-new candidate is never ready on its first run (conservative by design).
    Unfiled candidates that go quiet for CANDIDATE_STALE_DAYS are dropped."""
    key = None; sessions = []; filed = False
    i = 0
    while i < len(argv):
        if argv[i] == "--key": key = argv[i + 1]; i += 2
        elif argv[i] == "--session": sessions.append(argv[i + 1]); i += 2
        elif argv[i] == "--filed": filed = True; i += 1
        else: sys.exit(f"candidate: unknown arg {argv[i]}")
    if not key:
        sys.exit("candidate: --key is required")
    HOME.mkdir(parents=True, exist_ok=True)
    st = _state(); cands = st.setdefault("skill_candidates", {})
    now = int(time.time())
    for k in list(cands):                       # forget candidates that fizzled out
        if not cands[k].get("filed") and now - cands[k].get("last_seen", now) > CANDIDATE_STALE_DAYS * 86400:
            del cands[k]
    c = cands.setdefault(key, {"first_seen": now, "last_seen": now, "sessions": [], "filed": False})
    if filed:
        c["filed"] = True
    else:
        for s in sessions:
            if s not in c["sessions"]:
                c["sessions"].append(s)
        c["last_seen"] = now
    n = len(c["sessions"]); span = (now - c["first_seen"]) // 86400
    ready = (not c["filed"]) and n >= MIN_CANDIDATE_SESSIONS and span >= MIN_CANDIDATE_SPAN_DAYS
    STATE.write_text(json.dumps(st, indent=2))
    print(json.dumps({"key": key, "sessions": n, "span_days": span, "filed": c["filed"],
                      "ready": ready, "needs": {"sessions": MIN_CANDIDATE_SESSIONS,
                                                "span_days": MIN_CANDIDATE_SPAN_DAYS}}))

def cmd_report_path(date=None):
    """Where today's report goes: <REPORT_DIR>/report-<date>.md. Ensures the dir
    exists so the model can just Write to the printed path. Pass a date string to
    override (else caller stamps the date)."""
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    print(REPORT_DIR / f"report-{date}.md" if date else REPORT_DIR)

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
    """Roll THIS repo's watermark to now — only after a successful scan, so a
    crash mid-scan re-reads rather than silently skipping sessions. The
    watermark is namespaced by repo root so a cross-project batch run doesn't
    let one repo's roll skip transcripts in the repos scanned after it."""
    HOME.mkdir(parents=True, exist_ok=True)
    st = _state(); st.setdefault("scans", {})[_watermark_key()] = int(time.time())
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

ISSUE_LABEL = "hindsight"          # every filed issue carries this, so re-runs can find dups
ISSUE_PREFIX = "[hindsight] "      # title prefix: human-scannable + a coarse dedup key

def _gh(args, repo=None):
    """Run gh, returning (rc, stdout, stderr). `repo` adds -R owner/name so the
    call targets a chosen repo instead of cwd's remote."""
    cmd = ["gh", *args] + (["-R", repo] if repo else [])
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode, r.stdout.strip(), r.stderr.strip()

def _issue_title(raw):
    """Normalize a finding title into an idempotency-stable issue title: prefix
    once, collapse whitespace. Same finding -> same title -> dedup hit."""
    raw = " ".join(raw.split())
    return raw if raw.startswith(ISSUE_PREFIX) else ISSUE_PREFIX + raw

def _existing_issue(title, repo=None):
    """Return an existing issue number with this exact title (open or closed), or
    None. gh search is fuzzy, so filter to an exact title match in Python."""
    rc, out, _ = _gh(["issue", "list", "--state", "all", "--limit", "100",
                      "--search", f'{title} in:title', "--json", "number,title"], repo)
    if rc != 0 or not out:
        return None
    for it in json.loads(out):
        if it.get("title") == title:
            return it["number"]
    return None

def cmd_gh_issue(argv):
    """Create (or reuse) a GitHub issue for a hindsight finding. Deterministic
    given title+body+repo: dedups by exact title so re-runs never double-file.
    Body comes from --body-file (path, or '-' for stdin). Prints JSON with the
    issue number and url so the model can stamp it back into the report.

    Writes to GitHub ONLY with --yes (the user approved this issue, or opted in
    to unattended filing). Without it this is a read-only preview: it reports an
    existing dup if there is one, else {"draft": true, ...}, and creates nothing.

    Fails soft: if gh is missing/unauthed or there's no remote, prints
    {"error": ...} with rc=0-ish semantics so an unattended run logs and moves on
    rather than aborting the whole scan."""
    title = repo = body_file = None
    yes = False
    i = 0
    while i < len(argv):
        if argv[i] == "--yes": yes = True; i += 1
        elif argv[i] == "--title": title = argv[i + 1]; i += 2
        elif argv[i] == "--body-file": body_file = argv[i + 1]; i += 2
        elif argv[i] == "--repo": repo = argv[i + 1]; i += 2
        else: sys.exit(f"gh-issue: unknown arg {argv[i]}")
    if not title:
        sys.exit("gh-issue: --title is required")
    body = sys.stdin.read() if (body_file in (None, "-")) else Path(body_file).read_text()

    if not shutil.which("gh"):
        print(json.dumps({"error": "gh not installed", "title": title})); return
    # Resolve the target repo up front so a missing remote is a clean skip.
    # `gh repo view` takes the repo as a positional arg, not -R (unlike issue
    # create/list/view), so route it positionally instead of via _gh's -R.
    view = ["repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"]
    if repo:
        view.insert(2, repo)
    rc, slug, _ = _gh(view)
    if rc != 0:
        print(json.dumps({"error": "no gh repo (unauthed or no remote)", "title": title})); return

    title = _issue_title(title)
    existing = _existing_issue(title, repo)
    if existing:
        rc, url, _ = _gh(["issue", "view", str(existing), "--json", "url", "-q", ".url"], repo)
        print(json.dumps({"number": existing, "url": url, "existing": True, "repo": slug})); return
    if not yes:                                   # approval gate: preview, never write
        print(json.dumps({"draft": True, "title": title, "repo": slug})); return

    # Best-effort: ensure the label exists so --label doesn't fail the create.
    _gh(["label", "create", ISSUE_LABEL, "--force", "--color", "5319e7",
         "--description", "Filed by the hindsight skill"], repo)
    base = ["issue", "create", "--title", title, "--body", body]
    rc, out, err = _gh(base + ["--label", ISSUE_LABEL], repo)
    if rc != 0:                                   # label may be blocked; retry bare
        rc, out, err = _gh(base, repo)
    if rc != 0:
        print(json.dumps({"error": err or "gh issue create failed", "title": title})); return
    url = out.splitlines()[-1].strip()            # gh prints the new issue URL last
    num = url.rstrip("/").split("/")[-1]
    print(json.dumps({"number": int(num) if num.isdigit() else num, "url": url,
                      "existing": False, "repo": slug}))

def _cwd_of(transcript):
    """First `cwd` recorded in a transcript — recovers a project's real path from
    its lossy-encoded ~/.claude/projects dir name."""
    try:
        with open(transcript) as f:
            for line in f:
                cwd = json.loads(line).get("cwd")
                if cwd:
                    return cwd
    except Exception:
        pass
    return None

def cmd_list_projects(days=None):
    """Distinct git-repo roots with transcript activity in the last `days` (7),
    across ALL projects under ~/.claude/projects. For the nightly cross-project
    run: the driver cds into each root and runs the normal per-project flow, so
    each repo's memory/report/issues stay scoped. One root per line."""
    proj = Path.home() / ".claude" / "projects"
    if not proj.exists():
        return
    days = int(days or DEFAULT_FIRST_RUN_DAYS)
    floor = int(time.time()) - days * 86400
    roots, seen = [], set()
    for t in proj.glob("*/**/*.jsonl"):
        if "/subagents/" in str(t) or t.stat().st_mtime < floor:
            continue
        cwd = _cwd_of(t)
        if not cwd or not Path(cwd).exists():
            continue
        rc = subprocess.run(["git", "-C", cwd, "rev-parse", "--git-common-dir"],
                            capture_output=True, text=True)
        if rc.returncode != 0:
            continue
        common = Path(rc.stdout.strip())
        if not common.is_absolute():
            common = Path(cwd) / common
        root = str(common.resolve().parent)
        if root not in seen:
            seen.add(root); roots.append(root)
    for r in roots:
        print(r)

def selfcheck():
    import tempfile
    d = tempfile.mkdtemp()
    global HOME, STATE
    HOME = Path(d); STATE = HOME / "state.json"
    cmd_new_transcripts(days=1)          # must not error
    cmd_commit_scan()
    wk = _watermark_key()
    t1 = _state().get("scans", {}).get(wk)
    assert t1, "watermark not set"
    cmd_commit_scan()
    assert _state()["scans"][wk] >= t1, "watermark went backwards"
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
    # issue-title normalization: prefix once, collapse whitespace, idempotent
    assert _issue_title("Fix  the   thing") == "[hindsight] Fix the thing"
    assert _issue_title("[hindsight] Fix the thing") == "[hindsight] Fix the thing"
    assert _issue_title(_issue_title("x")) == "[hindsight] x", "double-prefix"
    # dedup helper: date-stripped, lowercased titles from MEMORY + archive
    titles = _entry_titles(mem)                    # mem still has the kept (top) entries
    assert all(not t[:4].isdigit() for t in titles), "date not stripped from title"
    assert "t1" in titles, "kept entry title not surfaced"
    assert titles == [t.lower() for t in titles], "titles not lowercased"
    # candidate longevity gate (Potential Skills + Skill Improvements)
    cmd_candidate(["--key", "demo-skill", "--session", "s1"])
    assert _state()["skill_candidates"]["demo-skill"]["sessions"] == ["s1"]
    cmd_candidate(["--key", "demo-skill", "--session", "s1", "--session", "s2"])
    st = _state(); assert st["skill_candidates"]["demo-skill"]["sessions"] == ["s1", "s2"], "session dedup"
    # not ready yet: only 2 sessions, span 0
    st["skill_candidates"]["demo-skill"]["first_seen"] -= (MIN_CANDIDATE_SPAN_DAYS + 1) * 86400
    STATE.write_text(json.dumps(st))
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cmd_candidate(["--key", "demo-skill", "--session", "s3"])   # now 3 sessions + aged span
    assert json.loads(buf.getvalue())["ready"] is True, "candidate should be ready after sessions+span"
    with contextlib.redirect_stdout(io.StringIO()):
        cmd_candidate(["--key", "demo-skill", "--filed"])
    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
        cmd_candidate(["--key", "demo-skill", "--session", "s4"])
    assert json.loads(buf2.getvalue())["ready"] is False, "filed candidate must not re-ready"
    # approval gate: gh-issue without --yes must never issue a write call
    global _gh
    real_gh, real_which, calls = _gh, shutil.which, []
    def fake_gh(args, repo=None):
        calls.append(args[:2])
        if args[:2] == ["repo", "view"]: return 0, "o/r", ""
        if args[:2] == ["issue", "list"]: return 0, "[]", ""
        if args[:2] == ["issue", "create"]: return 0, "https://github.com/o/r/issues/7", ""
        return 0, "", ""
    _gh, shutil.which = fake_gh, (lambda _: "/bin/gh")
    body = Path(d) / "body.md"; body.write_text("b")
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_gh_issue(["--title", "t", "--body-file", str(body)])
        assert json.loads(buf.getvalue())["draft"] is True, "no --yes should be a draft"
        assert not [c for c in calls if c[1] in ("create",)], "wrote to GitHub without --yes"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_gh_issue(["--title", "t", "--body-file", str(body), "--yes"])
        assert json.loads(buf.getvalue())["number"] == 7, "--yes should file"
    finally:
        _gh, shutil.which = real_gh, real_which
    print("selfcheck ok")

if __name__ == "__main__":
    a = sys.argv[1:]
    if not a:
        sys.exit("usage: hindsight.py {new-transcripts [days]|list-projects [days]|"
                 "memory-path|memory-titles|report-path [date]|"
                 "gh-issue --title T [--body-file F|-] [--repo SLUG] [--yes]|"
                 "candidate --key SLUG [--session ID]...|[--filed]|"
                 "prune [cap_bytes]|commit-scan|selfcheck}")
    if a[0] == "new-transcripts": cmd_new_transcripts(a[1] if len(a) > 1 else None)
    elif a[0] == "list-projects": cmd_list_projects(a[1] if len(a) > 1 else None)
    elif a[0] == "memory-path": cmd_memory_path()
    elif a[0] == "memory-titles": cmd_memory_titles()
    elif a[0] == "report-path": cmd_report_path(a[1] if len(a) > 1 else None)
    elif a[0] == "gh-issue": cmd_gh_issue(a[1:])
    elif a[0] == "candidate": cmd_candidate(a[1:])
    elif a[0] == "prune": cmd_prune(a[1] if len(a) > 1 else None)
    elif a[0] == "commit-scan": cmd_commit_scan()
    elif a[0] == "selfcheck": selfcheck()
    else: sys.exit(f"unknown: {a[0]}")
