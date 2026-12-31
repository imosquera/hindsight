#!/usr/bin/env python3
"""hindsight bookkeeping — the deterministic parts that must be reliable when
run unattended. Everything that requires judgment (reading transcripts,
deciding what's a learning) is the model's job. This lists new transcripts,
rolls the per-repo watermark, keeps the candidate ledger, redacts and files
issues, and prunes MEMORY.md.

ponytail: one script, no DB. state.json holds the watermarks and the ledger; the
report is the artifact and MEMORY.md is the durable store.
"""
import argparse, contextlib, fcntl, json, os, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path

HOME = Path(os.environ.get("HINDSIGHT_HOME") or Path.home() / ".claude" / "skill-learnings")
STATE = HOME / "state.json"
# Reports quote private transcripts, so the default stays outside any repo checkout.
# `or`: an empty override would otherwise mean the cwd, i.e. the repo being scanned.
REPORT_DIR = Path(os.environ.get("HINDSIGHT_REPORT_DIR") or HOME / "reports")
DEFAULT_FIRST_RUN_DAYS = 3  # first run has no watermark; don't drown in months of history
# Suggesting a new skill OR a skill change is cheap to over-do and annoying to
# get wrong, so Potential Skills, Skill Improvements and Parallelization
# Opportunities must recur across many sessions AND persist over several days
# before earning an issue. Only Script Extractions (one concrete deterministic
# step) skip this gate.
MIN_CANDIDATE_SESSIONS = 3   # distinct sessions the pattern showed up in
MIN_CANDIDATE_SPAN_DAYS = 3  # elapsed time since hindsight first noticed it
CANDIDATE_STALE_DAYS = 45    # drop unfiled candidates that stop recurring
MARK_START, MARK_END = "<!-- hindsight:start -->", "<!-- hindsight:end -->"
CAP_BYTES = 6144            # MEMORY.md loads every session; keep it ~1.5k tokens

def _write_atomic(path, text):
    """Write via a temp file + rename, so a crash or full disk mid-write leaves
    the old content intact. Resolves symlinks so the link itself survives."""
    path = Path(path).resolve()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text); f.flush(); os.fsync(f.fileno())
        if path.exists():
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise

def _state():
    """Parsed state.json; {} if missing. An unparseable file is set aside and
    treated as empty, so one bad write can't break every later run."""
    try:
        st = json.loads(STATE.read_text(encoding="utf-8"))
        if isinstance(st, dict):
            return st
    except FileNotFoundError:
        return {}
    except ValueError:                          # JSONDecodeError, UnicodeDecodeError
        pass
    bad = STATE.with_name("state.json.corrupt")
    shutil.copyfile(STATE, bad)
    print(f"warning: {STATE} is unreadable; treating it as empty (copy kept at {bad})", file=sys.stderr)
    return {}

@contextlib.contextmanager
def _state_update():
    """Locked read-modify-write of state.json: yields the dict, saves it on clean
    exit. The lock keeps a nightly and a manual run from dropping each other's
    updates. Not reentrant."""
    HOME.mkdir(parents=True, exist_ok=True)
    with open(HOME / "state.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)        # released when the file closes
        st = _state()
        yield st
        _write_atomic(STATE, json.dumps(st, indent=2))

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
    # Claude Code names a project dir by replacing every non-alphanumeric with "-".
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))

def _memory_path():
    return Path.home() / ".claude" / "projects" / _encode(_repo_root()) / "memory" / "MEMORY.md"

def _project_dirs():
    """This repo's transcript dirs: the main project dir plus its worktrees',
    both sibling <repo>.worktrees/* (encoded <enc>-worktrees-*) and
    <repo>/.claude/worktrees/* (encoded <enc>--claude-worktrees-*). Scoping here,
    rather than all of ~/.claude/projects, keeps other projects' learnings out of
    this memory. Raises OSError if the projects dir can't be listed."""
    proj = Path.home() / ".claude" / "projects"
    enc = _encode(_repo_root())
    try:
        names = os.listdir(proj)
    except FileNotFoundError:
        return []
    worktrees = (f"{enc}-worktrees-", f"{enc}--claude-worktrees-")
    return [proj / enc] + sorted(proj / n for n in names if n.startswith(worktrees))

def _transcripts(dirs, onerror):
    """Yield (path, mtime) for each transcript under `dirs`, minus subagent logs
    (low-signal noise that inflates counts). OSErrors go to `onerror`, except for
    anything that simply isn't there (e.g. deleted while we were listing)."""
    def report(e):
        if not isinstance(e, (FileNotFoundError, NotADirectoryError)):
            onerror(e)
    for d in dirs:
        for root, subdirs, files in os.walk(d, onerror=report):
            subdirs[:] = [s for s in subdirs if s != "subagents"]
            for name in files:
                if name.endswith(".jsonl"):
                    path = os.path.join(root, name)
                    try:
                        mtime = os.stat(path).st_mtime
                    except OSError as e:
                        report(e)
                    else:
                        yield path, mtime

def cmd_new_transcripts(days=None):
    """Transcript paths for THIS project (main + worktrees) modified since the
    last scan, never looking back more than `days` (DEFAULT_FIRST_RUN_DAYS). If
    that window leaves out unscanned transcripts, stderr says how many.

    Records this scan's start time as pending for commit-scan. If the listing
    fails, exits 1 with nothing pending, so the watermark can't move past
    transcripts we never saw."""
    start = int(time.time())                    # before listing: later writes are the next scan's
    days = days or DEFAULT_FIRST_RUN_DAYS
    floor = start - days * 86400
    key = _watermark_key()
    with _state_update() as st:
        st.setdefault("pending_scans", {}).pop(key, None)   # left by a run that never committed
    # Per-repo watermark: the nightly cross-project run scans several repos in
    # sequence, so a single shared watermark would let the first repo's fresh
    # commit-scan mask older transcripts in every repo scanned after it.
    prev = st.get("scans", {}).get(key, 0)
    if prev > start:
        print("warning: this repo's last scan time is in the future (was the clock wrong?); "
              f"ignoring it and looking back {days} days", file=sys.stderr)
        prev = 0
    errors, new, skipped = [], [], 0
    try:
        for path, mtime in _transcripts(_project_dirs(), errors.append):
            if mtime >= max(prev, floor):
                new.append(path)
            elif prev and mtime >= prev:
                skipped += 1
    except OSError as e:
        errors.append(e)
    if errors:
        for e in errors:
            print(f"error: could not list transcripts: {e}", file=sys.stderr)
        sys.exit(1)
    if skipped:
        need = (start - prev) // 86400 + 1
        print(f"warning: {skipped} unscanned transcript(s) are older than the {days}-day window and were "
              f"left out; run `new-transcripts {need}` before commit-scan to include them", file=sys.stderr)
    for path in new:
        print(path)
    sys.stdout.flush()
    with _state_update() as st:
        st.setdefault("pending_scans", {})[key] = start

def cmd_memory_path():
    """MAIN repo's MEMORY.md, even from a linked worktree (a worktree's own
    memory dir is throwaway; writing there fragments learnings)."""
    print(_memory_path())

def cmd_candidate(key, sessions=(), filed=False):
    """Longevity gate for the three *suggestion* categories — **Potential Skills**
    (propose a NEW skill), **Skill Improvements** (change an existing skill) and
    **Parallelization Opportunities** (fan serial work out to subagents). All are
    cheap to over-suggest and annoying to get wrong, so none earns a
    GitHub issue until the pattern has recurred across MIN_CANDIDATE_SESSIONS
    distinct sessions AND persisted MIN_CANDIDATE_SPAN_DAYS. (Script Extractions
    point at one concrete deterministic step and skip this gate.)

    Usage:
      candidate --key <slug> [--session <id>]...   record sighting(s)
      candidate --key <slug> --filed               mark it filed (stop prompting)

    `key` is a stable slug the model picks — namespace it by kind so the
    categories never collide: `skill:<name>` for a proposed skill,
    `improve:<skill>` for an improvement, `parallelize:<skill>` for a
    serial-to-parallel restructuring (e.g. `skill:domain-availability`,
    `improve:ads-audit`). `sessions` are the session IDs it was seen in; `filed`
    marks it filed instead of recording a sighting. The same idea must reuse the
    same key across runs for counts to accrue. Prints JSON with {sessions, span_days, ready, filed}. Only
    file the issue when `ready` is true. Span is measured from first-noticed, so a
    brand-new candidate is never ready on its first run (conservative by design).
    Unfiled candidates that go quiet for CANDIDATE_STALE_DAYS are dropped."""
    now = int(time.time())
    with _state_update() as st:
        cands = st.setdefault("skill_candidates", {})
        for k in list(cands):                   # forget candidates that fizzled out
            if not cands[k].get("filed") and now - cands[k].get("last_seen", now) > CANDIDATE_STALE_DAYS * 86400:
                del cands[k]
        c = cands.setdefault(key, {"first_seen": now, "last_seen": now, "sessions": [], "filed": False})
        if filed:
            c["filed"] = True
        else:
            c["sessions"] += [x for x in dict.fromkeys(sessions) if x not in c["sessions"]]
            c["last_seen"] = now
    n = len(c["sessions"]); span = (now - c["first_seen"]) // 86400
    ready = (not c["filed"]) and n >= MIN_CANDIDATE_SESSIONS and span >= MIN_CANDIDATE_SPAN_DAYS
    print(json.dumps({"key": key, "sessions": n, "span_days": span, "filed": c["filed"],
                      "ready": ready, "needs": {"sessions": MIN_CANDIDATE_SESSIONS,
                                                "span_days": MIN_CANDIDATE_SPAN_DAYS}}))

def _report_date(s):
    """The date becomes part of a filename: exactly YYYY-MM-DD, and a real day.
    strptime alone would also take 2026-1-5."""
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", s):
        raise ValueError(s)
    time.strptime(s, "%Y-%m-%d")
    return s
_report_date.__name__ = "YYYY-MM-DD date"       # argparse puts this in its error message

def cmd_report_path(date=None):
    """Where a day's report goes: <REPORT_DIR>/report-<date>.md, or just the dir
    without a date. Creates the dir (owner-only) if missing, so the model can
    just Write to the printed path."""
    REPORT_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    print(REPORT_DIR / f"report-{date}.md" if date else REPORT_DIR)

# An entry header is a whole line `**YYYY-MM-DD — Title**` (em dash, en dash or
# hyphen). Other bold lines (`**Why**`, `**Note:** ...`) are entry body. A title
# may hold `**` only inside backticks (`**kwargs`, `src/**`).
ENTRY_HEADER = re.compile(
    r"^\*\*\d{4}-\d{2}-\d{2}[ \t]*[—–-][ \t]*"
    r"((?:`[^`\n]*`|[^`*\n]|\*(?!\*)|`(?![^`\n]*`))+)\*\*[ \t\r]*$", re.M)
POINTER = re.compile(r"^[ \t]*[-*][ \t]+\[((?:(?!\]\().)+)\]\([^)\n]*\.md[^)\n]*\)", re.M)

def _entry_titles(path):
    """Entry titles in a MEMORY-style file, without the leading date so dedup keys
    on the SUBSTANCE, not the day it landed."""
    if not Path(path).exists():
        return []
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    return [t.strip().lower() for t in ENTRY_HEADER.findall(text)]

def _frontmatter_titles(path):
    """`name` and `description` from a memory file's YAML frontmatter. Reads only
    top-level plain, quoted and block (`>-`, `|`) scalars, folded to one line."""
    lines = Path(path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
    if not lines or lines[0].rstrip() != "---":
        return []
    fields, key = {}, None
    for line in lines[1:]:
        if line.rstrip() == "---":
            break
        m = re.match(r"([\w-]+):(?:\s+(.*))?$", line)
        if m:
            key = m.group(1); fields[key] = [m.group(2) or ""]
        elif key and (not line.strip() or line[0] in " \t"):
            fields[key].append(line)            # continuation of the value above
        else:
            key = None
    else:
        return []                               # never closed: not frontmatter
    out = []
    for parts in (fields.get("name", []), fields.get("description", [])):
        if parts and re.match(r"[>|][-+\d]*\s*(#.*)?$", parts[0]):
            v = " ".join(parts[1:])
        else:
            v = " ".join(parts).strip()
            m = re.match(r"""(?:"((?:[^"\\]|\\.)*)"|'((?:[^']|'')*)')\s*(?:#.*)?$""", v)
            if m and m.group(1) is not None:
                v = m.group(1)
                try:
                    v = json.loads(f'"{v}"', strict=False)
                except ValueError:              # an escape YAML has and JSON doesn't
                    pass
            elif m:
                v = m.group(2).replace("''", "'")
        v = " ".join(v.split()).lower()
        if v:
            out.append(v)
    return out

def cmd_memory_titles(mem=None):
    """What memory already holds, lowercased, one per line: entry titles in
    MEMORY.md AND MEMORY.archive.md (date-stripped), MEMORY.md's `- [Title](file.md)`
    pointers, and the name/description of the one-fact files beside it. Read these
    before prepending so a learning already captured is not re-added."""
    mem = Path(mem) if mem else _memory_path()
    arch = mem.parent / "MEMORY.archive.md"
    titles = _entry_titles(mem) + _entry_titles(arch)
    if mem.exists():
        text = mem.read_text(encoding="utf-8", errors="replace")
        titles += [t.strip().lower() for t in POINTER.findall(text)]
    for f in sorted(mem.parent.glob("*.md")):
        if f.name not in (mem.name, arch.name) and f.is_file():
            titles += _frontmatter_titles(f)
    for t in dict.fromkeys(titles):
        print(t)

def cmd_commit_scan():
    """Roll THIS repo's watermark to the START of the scan new-transcripts
    recorded, so a session written to during the run is picked up next time. Call
    it only after a successful scan: a crash then re-reads rather than skips. The
    watermark is namespaced by repo root so a cross-project batch run doesn't
    let one repo's roll skip transcripts in the repos scanned after it."""
    key = _watermark_key()
    with _state_update() as st:
        start = st.get("pending_scans", {}).pop(key, None)
        if start is None:
            print(json.dumps({"error": "no pending scan for this repo; run new-transcripts first"}))
            sys.exit(1)                         # leaves state.json untouched
        scans = st.setdefault("scans", {})
        prev = scans.get(key, 0)
        scans[key] = start if prev > time.time() else max(start, prev)  # future = bad clock
    print(json.dumps(st))

def _split_entries(region):
    """Cut the fenced region at its entry headers: (text before the first header,
    [entry, ...]). Joined back together the pieces are exactly `region`."""
    cuts = [m.start() for m in ENTRY_HEADER.finditer(region)] + [len(region)]
    return region[:cuts[0]], [region[i:j] for i, j in zip(cuts, cuts[1:])]

def cmd_prune(cap=None, mem=None):
    """Keep MEMORY.md small (it loads every session). Entries are newest-first
    inside the fenced region, so archive from the BOTTOM (oldest) to
    MEMORY.archive.md until the file fits the byte cap. Only the fenced region is
    touched — the curated index pointers below MARK_END are never moved."""
    cap = int(cap or CAP_BYTES)
    mem = Path(mem) if mem else _memory_path()
    if not mem.exists():
        print(json.dumps({"skipped": "no MEMORY.md"})); return
    text = mem.read_bytes().decode("utf-8")    # bytes: keep line endings as they are
    head, start, rest = text.partition(MARK_START)
    region, end, tail = rest.partition(MARK_END)
    if not start or not end:                   # missing, or end only before start
        print(json.dumps({"skipped": "no hindsight markers — nothing to prune"})); return
    intro, blocks = _split_entries(region)     # intro is never archived
    archived = []
    while len(text.encode()) > cap and len(blocks) > 1:
        archived.append(blocks.pop().rstrip())  # pop oldest (bottom)
        text = head + start + intro + "".join(blocks).rstrip() + "\n" + end + tail
    if archived:
        arch = mem.parent / "MEMORY.archive.md"
        prev = (arch.read_bytes().decode("utf-8") if arch.exists()
                else "# Archived learnings (pruned from MEMORY.md)\n")
        # archive first: a crash in between duplicates entries rather than losing them
        _write_atomic(arch, prev.rstrip() + "\n\n" + "\n\n".join(archived) + "\n")
        _write_atomic(mem, text)
    print(json.dumps({"archived": len(archived), "kept": len(blocks),
                      "bytes": len(text.encode()), "cap": cap}))

ISSUE_LABEL = "hindsight"          # every filed issue carries this, so re-runs can find dups
ISSUE_PREFIX = "[hindsight] "      # title prefix: human-scannable + a coarse dedup key

# Most to least private. gh-issue compares source and target on this scale.
VISIBILITY = {"PRIVATE": 0, "INTERNAL": 1, "PUBLIC": 2}
REDACTED = "[REDACTED]"

# Start of a token: not mid-word, but right after an escape ("\n" in quoted JSON,
# "%3D" in a URL) still counts.
_START = r"(?:(?<![A-Za-z0-9])|(?<=\\[nrt])|(?<=%[0-9A-Fa-f]{2}))"
# (pattern, replacement), applied in this order around _ASSIGN; see _redact.
_HEADER_RULES = [(re.compile(rx), rep) for rx, rep in (
    # An unterminated key block is a cut-off quote: drop everything after BEGIN.
    (r"(?s)-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----"
     r".*?(?:-----END [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----|\Z)", REDACTED),
    (r"(?<=://)(?!(?:git|\[REDACTED\])@)(?:[^\s/?#\"'<>`]*@"
     r"|[^\s/:@\"'<>`]*:(?!\d+/)(?:(?!://)[^\s\"'<>`])*?@)", REDACTED + "@"),
    (r"(?i)(authorization[\"'`\\*]*[ \t]*[:=]\**[ \t]*[\"'`\\]*)(?!(?:[\w-]+[ \t]+)?\[REDACTED\])"
     r"(?![a-z]+[ \t]+(?:is|are|was|must|should|not|and|or|for|to|in|has)\b)"            # prose
     r"(?:[A-Za-z][\w-]*[ \t]+)?[^\s\"'`\\]+", r"\1" + REDACTED),
    (r"(?i)(\b(?:set-)?cookie[\"'`\\*]*[ \t]*:\**[ \t]*[\"'`\\]*)[^\s=\"'`]{1,256}=[^\r\n\"'`]*", r"\1" + REDACTED),
    (r"(?i)\b((?:bearer|basic)[ \t]+)(?=[^\s\"'`]*\d|[^\s\"'`]{20})[A-Za-z0-9._~+/=-]{8,}", r"\1" + REDACTED),
    (r"(\bcurl\b[^\n|;]{0,300}?[ ](?:-u|--user)[ =]*[\"']?[^\s:\"']+:|(?:\bsshpass|\bmysql\w*|\bdocker login)\b"
     r"[^\n|;]{0,300}?[ ]-p[ ]?[\"']?)(?!\[REDACTED\]|\$[A-Z{])[^\s\"'`]+", r"\1" + REDACTED),
    # A secret-ish name with no = or colon before the value: API key `x`, | password | x |,
    # or a value on the next line. Needs a digit, plus quoting, a table cell or length.
    (r"(?i)((?<![\w.-])[\w.-]*?(?:secret|token(?!i[sz]|s)|passw(?:or)?d|passphrase|pwd|credential"
     r"|(?:api|access|private)[ -]key|_key)\w{0,40}[\"'`\\*]*"
     r"(?::[ \t]*(?:[|>][-+]?)?[ \t]*\r?\n[ \t]*(?=\S{6,}[ \t]*(?:[\r\n]|\Z))"
     r"|[ \t]*\|[ \t*`]*(?=[^\s|`]{4,}[ \t*`]*\|)|[ \t]+[\"'`(](?=[^\s\"'`)]{6,}[\"'`)])"
     r"|(?:[ \t]+|\r?\n[ \t]*)\(?(?!\S*(?:://|\.[a-z]{1,4}\b))(?=[^\s|\"'`<>()]{16})))"
     r"(?=[^\s|\"'`<>()]*\d)[^\s|\"'`<>()]+", r"\1" + REDACTED),
)]
_TOKEN_RULES = [(re.compile(rx), rep) for rx, rep in (
    (r"gh[pousr]_[A-Za-z0-9_.-]{16,}|github_pat_\w{16,}|glpat-[\w-]{16,}", REDACTED),
    (r"(?:AKIA|ASIA|ABIA|ACCA)[A-Z0-9]{16}", REDACTED),
    (_START + r"sk-(?=[\w-]{0,200}[A-Z0-9])[\w-]{16,}", REDACTED),         # Anthropic, OpenAI
    (_START + r"[rsp]k_(?:live|test)_\w{10,}|whsec_[\w+/=]{16,}", REDACTED),  # Stripe
    (r"xox[a-z](?:\.xox[a-z])?-[\w-]{8,}|xapp-[\w-]{8,}", REDACTED),          # Slack
    (r"hooks\.slack\.com/(?:services|workflows|triggers)/[\w/-]+"
     r"|discord(?:app)?\.com/api/webhooks/[\w/-]+", REDACTED),
    (r"AIza[\w-]{30,}|ya29\.[\w.-]{16,}|GOCSPX-[\w-]{16,}|1//0[\w-]{20,}", REDACTED),  # Google
    (r"npm_[A-Za-z0-9]{30,}|pypi-[\w-]{30,}|" + _START + r"hf_[A-Za-z0-9]{30,}", REDACTED),
    (_START + r"(?:SG\.[\w-]{16,}\.|hvs\.|dckr_pat_|dop_v1_|shpat_|ATATT3x|lin_api_|ntn_|sbp_|sntrys_|tskey-"
     r"|AGE-SECRET-KEY-1)[\w.=+/-]{16,}", REDACTED),
    (r"eyJ[\w-]{16,}(?:\.[\w-]*)*", REDACTED),                                # JWT
    (r"(?<![\w.+%-])(?!git@)[\w.+%-]+(?:@|%40)(?!\dx\.)(?:[\w-]+\.)+[A-Za-z]{2,}", REDACTED),  # email
    # Home paths, plus their dash-encoded form in ~/.claude/projects dir names.
    (r"(?:(?<![\w.-])|(?<=\\[nrt])|(?<=/Data)|(?<=-[A-Z]))/(?:Users|home)/(?!Shared\b)"
     r"[^/\s\"'`<>|:;,)\]}*\\]+", "~"),
    (r"(?i)\b[A-Z]:\\{1,2}Users\\{1,2}[^\\/\s\"'`<>|:;,]+", "~"),
    (r"(?<!\w)-(?:Users|home)-[^-/\s\"'`]+", "~"),
    (r"(?i)[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}|\bsession_[a-z0-9]{20,}", REDACTED),
)]
# NAME = value, "name": "value", **Name:** value, --name value, <name>value</name>, and
# "name is value", for secret-ish names.
_ASSIGN = re.compile(r"""(?ix)
    (?P<pre> (?<![\w.-]) (?P<flag> -- )?
        (?P<key> [\w.-]*? (?: secret | token(?!i[sz]) | passw(?:or)?d | passphrase | pwd | credential
                            | (?<![a-z0-9]) pass (?![a-z0-9]) | _auth (?![a-z0-9])
                            | (?:api|access|private)[ ]key | key ) [\w.-]{0,40} )
        (?: ["'`\\*]* [ \t]*
            (?P<sep> :[ \t]*[a-z][\w.\[\]|]*[ \t]+=(?!=) | := | => | ={1,3} | :
                    | (?<=\s) is (?=\s) | (?<=\w) > (?=[^\s<"'`]) ) \** [ \t]*
          | (?(flag) [ \t]+ (?=[^\s-]) | (?!) ) ) )
    (?: (?P<q> \\*["'`]) (?P<quoted> (?: \\. | [^\\\r\n] )*? ) (?P=q)
      | (?P<cut> \\*["'`] [^\r\n]* )
      | (?! [\w.-]+ : (?:[ \t]|$) ) (?P<bare> [^\s"'`<>]+ ) )""")

def _redact_assign(m):
    """Replacement for one _ASSIGN match, or None if the value isn't a secret."""
    key, sep, q = m["key"], m["sep"], m["q"] or ""
    val = m["quoted"] if m["quoted"] is not None else m["cut"] or m["bare"]
    core = val.rstrip(".,;)")
    if core in ("", REDACTED) or re.fullmatch(
            r"(?i:true|false|null|none|nil|undefined|await|inherit|string|str)|\$\{\{(?:secrets\.\w+\}\})?|\$\{?[A-Z_][A-Z0-9_]*\}?|<[^<>]*>|[\[{(]+", core):
        return None
    # Clear code: os.environ["X"], getToken(), args.password.
    if m["bare"] and re.fullmatch(r"[A-Za-z_]+(?:\.[A-Za-z_]+)*(?:\([A-Za-z_.]*\)|[(\[])[.,;)]*"
                                  r"|(?i:[a-z_]+\.(?:[a-z_]+\.)*[a-z_]*(?:key|token|secret|password))[.,;)]*", val):
        return None
    # Counts ("max_tokens: 4096", "pass: 12") and file:line references aren't secrets.
    if re.search(r"(?i)(?:token|secret|password|credential|key)s$|max.?token|^pass$"
                 r"|token.?(?:count|limit|budget|usage|size)", key) \
            and re.fullmatch(r"~?\d[\d.,_]*[kKmMbB%]?(?:/\w+)?", core):
        return None
    if sep == ":" and re.search(r"\.(?!pass|pwd|key)\w{1,5}$", key) and re.fullmatch(r"\d+(?:[-:]\d+)*", core):
        return None
    if not re.search(r"(?i)secret|token|passw|passphrase|pwd|credential|pass(?![a-z])|_auth"
                     r"|(?:api|access|private|signing|encryption|master|account)[_. -]?key", key) \
            and not re.search(r"(?:^|_)KEY\d*$", key):
        # Any other name with "key" in it is usually harmless (cache_key, keyboard).
        if not (re.search(r"(?i)key$", key) and len(core) >= 12 and re.search(r"\d", core) or len(core) > 500):
            return None
    if m["bare"] and (sep or ":").lower() in (":", "is", ">"):
        # "Token: refresh it" is prose; "password: hunter2" isn't. A lone word counts
        # only as a whole "name: value" line.
        start, end = m.string.rfind("\n", 0, m.start()) + 1, m.string.find("\n", m.end())
        alone = sep == ":" and not (m.string[start:m.start()].strip(" \t\r>*+-\"'`")
                                   or m.string[m.end():end if end >= 0 else None].strip())
        if not (alone or len(core) >= 20 or re.search(r"\d|[^\w\s.,'/()-]|[a-z][A-Z]", core)):
            return None
    return m["pre"] + q + REDACTED + q

def _redact(text):
    """(text, count) with secrets, emails, home paths and session IDs removed.
    Issues can be public, so when in doubt this removes too much. Idempotent, so
    a redacted preview can be passed back in and still dedups."""
    count = 0
    def apply(rules):
        nonlocal text, count
        for rx, rep in rules:
            text, n = rx.subn(rep, text)
            count += n
    apply(_HEADER_RULES)
    out, pos = "", 0                              # not sub(): a kept value may hold another assignment
    m = _ASSIGN.search(text)
    while m:
        new = _redact_assign(m)
        end = m.end("pre") if new is None else m.end()
        out += text[pos:m.start()] + (m["pre"] if new is None else new)
        count += new is not None
        pos, m = end, _ASSIGN.search(text, end)
    text = out + text[pos:]
    home = str(Path.home())                       # may be somewhere unusual, e.g. /root
    if len(home) > 1:
        start = r"(?i)" if home.count("/") > 1 else r"(?i)(?<![\w.-])"    # don't hit "x/root"
        apply([(re.compile(start + re.escape(home) + r"(?![\w-])"), "~"),
               (re.compile(r"(?<!\w)" + re.escape(re.sub(r"[^A-Za-z0-9]", "-", home)) + r"(?![A-Za-z0-9])"), "~")])
    apply(_TOKEN_RULES)
    return text, count

def _gh(args, repo=None):
    """Run gh, returning (rc, stdout, stderr). `repo` adds -R so the call targets a
    chosen repo instead of cwd's remote. stderr is redacted: gh can echo its input."""
    cmd = ["gh", *args] + (["-R", repo] if repo else [])
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode, r.stdout.strip(), _redact(r.stderr.strip())[0]

def _repo_info(repo=None):
    """{"nameWithOwner", "visibility", "url"} for `repo` (default: cwd's), or None."""
    # `gh repo view` takes the repo as a positional arg, not -R.
    rc, out, _ = _gh(["repo", "view", "--json", "nameWithOwner,visibility,url"] + (["--", repo] if repo else []))
    try:
        info = json.loads(out) if rc == 0 else None
    except ValueError:
        return None
    return info if isinstance(info, dict) and info.get("url") else None

def _source_visibility():
    """Rank of the repo the finding came from (cwd). That is the most private of all
    its remotes: gh alone would pick a private fork's public upstream. Anything that
    can't be looked up counts as private."""
    r = subprocess.run(["git", "remote", "-v"], capture_output=True, text=True)
    urls = {line.split("\t")[1].rsplit(" (", 1)[0] for line in r.stdout.splitlines() if "\t" in line}
    urls = {re.sub(r"(?<=://)[^/@]*@", "", u) if u.startswith("http") else u for u in urls}
    return min([VISIBILITY.get((_repo_info(u) or {}).get("visibility"), 0) for u in sorted(urls)], default=0)

def _issue_title(raw):
    """Normalize a finding title into an idempotency-stable issue title: prefix
    once, collapse whitespace. Same finding -> same title -> dedup hit."""
    raw = " ".join(raw.split())
    return raw if raw.startswith(ISSUE_PREFIX) else ISSUE_PREFIX + raw

def _existing_issue(title, repo=None):
    """Return an existing issue number with this exact title (open or closed), or
    None. gh search is fuzzy, so filter to an exact title match in Python.
    Raises ValueError if the lookup fails, so a failure can't pass for "no dup"."""
    rc, out, err = _gh(["issue", "list", "--state", "all", "--limit", "100",
                        "--search", f'{title} in:title', "--json", "number,title"], repo)
    if rc != 0:
        raise ValueError(err)
    for it in json.loads(out):
        if it.get("title") == title:
            return it["number"]
    return None

def _read_body(body_file):
    """Issue body from stdin, or from a file in HOME/drafts. Nowhere else: a
    transcript that steers the model must not get an arbitrary file published."""
    if body_file in (None, "-"):
        return sys.stdin.read()
    path, drafts = Path(body_file).resolve(), (HOME / "drafts").resolve()
    if drafts not in path.parents or not path.is_file():
        raise ValueError("not a file in the drafts dir")
    return path.read_text(encoding="utf-8")

def cmd_gh_issue(title, body_file=None, repo=None, yes=False, allow_public=False):
    """Create (or reuse) a GitHub issue for a hindsight finding. Deterministic
    given title+body+repo: dedups by exact title so re-runs never double-file.
    Title and body are redacted before anything else sees them. Prints JSON with
    the issue number and url so the model can stamp it back into the report.

    Writes to GitHub ONLY with --yes (the user approved this issue, or opted in
    to unattended filing). Without it this is a read-only preview: it reports an
    existing dup if there is one, else {"draft": true, ...}, and creates nothing.
    A target more visible than the cwd repo also needs --allow-public.

    Fails soft: if gh is missing/unauthed, there's no remote, or a lookup fails,
    prints {"error": ...} with rc=0-ish semantics so an unattended run logs and
    moves on rather than aborting the whole scan. Nothing is filed then."""
    title, in_title = _redact(_issue_title(title))    # collapse first: a value may follow a newline
    try:
        body, in_body = _redact(_read_body(body_file))
    except (OSError, ValueError, RuntimeError):   # RuntimeError: symlink loop on 3.9
        print(json.dumps({"error": "can't read the body: --body-file must be - (stdin) or a readable "
                                   "UTF-8 file inside <HINDSIGHT_HOME>/drafts/", "title": title})); return

    if not shutil.which("gh"):
        print(json.dumps({"error": "gh not installed", "title": title})); return
    # Resolve the target up front so a missing remote is a clean skip, and use its
    # URL from here on so the repo that was checked is the one written to.
    info = _repo_info(repo)
    if not info:
        print(json.dumps({"error": "no gh repo (unauthed or no remote)", "title": title})); return
    target, slug = info["url"], info.get("nameWithOwner")
    visibility = info.get("visibility") if info.get("visibility") in VISIBILITY else "PUBLIC"

    try:
        existing = _existing_issue(title, target)
    except ValueError:
        print(json.dumps({"error": "couldn't check for an existing issue", "title": title, "repo": slug})); return
    if existing:
        rc, url, _ = _gh(["issue", "view", str(existing), "--json", "url", "-q", ".url"], target)
        print(json.dumps({"number": existing, "url": url, "existing": True, "repo": slug})); return
    draft = {"title": title, "repo": slug, "visibility": visibility, "redacted": in_title + in_body, "body": body}
    exposes = VISIBILITY[visibility] > _source_visibility()
    if exposes:
        draft["needs_allow_public"] = True
    if not yes:                                   # approval gate: preview, never write
        print(json.dumps({"draft": True, **draft})); return
    if exposes and not allow_public:
        print(json.dumps({"blocked": f"{slug} is {visibility}, more visible than the source repo; filing needs "
                                     "--allow-public after the user approves this draft", **draft})); return

    # Best-effort: ensure the label exists so --label doesn't fail the create.
    # No --force: that would overwrite the color/description of a label already there.
    _gh(["label", "create", ISSUE_LABEL, "--color", "5319e7",
         "--description", "Filed by the hindsight skill"], target)
    base = ["issue", "create", "--title", title, "--body", body]
    rc, out, err = _gh(base + ["--label", ISSUE_LABEL], target)
    if rc != 0:                                   # label may be blocked; retry bare
        rc, out, err = _gh(base, target)
    if rc != 0:
        print(json.dumps({"error": err or "gh issue create failed", "title": title})); return
    url = out.splitlines()[-1].strip()            # gh prints the new issue URL last
    num = url.rstrip("/").split("/")[-1]
    print(json.dumps({"number": int(num) if num.isdigit() else num, "url": url,
                      "existing": False, "repo": slug}))

def _cwd_of(transcript):
    """First `cwd` recorded in a transcript — recovers a project's real path from
    its lossy-encoded ~/.claude/projects dir name. None if there isn't one."""
    with open(transcript, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except (ValueError, RecursionError):    # e.g. a half-written line
                continue
            cwd = rec.get("cwd") if isinstance(rec, dict) else None
            if cwd and isinstance(cwd, str):
                return cwd
    return None

def _root_of(cwd):
    """Main-repo root for a session's cwd, or None. A deleted worktree's sessions
    still belong to its repo, so fall back to the path before the worktree part."""
    if not os.path.isdir(cwd):
        cwd = re.split(r"/\.claude/worktrees/|\.worktrees/", cwd)[0]
        if not os.path.isdir(cwd):
            return None
    rc = subprocess.run(["git", "-C", cwd, "rev-parse", "--git-common-dir"],
                        capture_output=True, text=True)
    if rc.returncode != 0:
        return None
    return str((Path(cwd) / rc.stdout.strip()).resolve().parent)

def cmd_list_projects(days=None):
    """Distinct git-repo roots with transcript activity in the last `days`
    (DEFAULT_FIRST_RUN_DAYS) or since that repo's own last scan, across ALL
    projects under ~/.claude/projects. For the nightly cross-project run: the
    driver cds into each root and runs the normal per-project flow, so each
    repo's memory/report/issues stay scoped. One root per line."""
    proj = Path.home() / ".claude" / "projects"
    if not proj.exists():
        return
    floor = int(time.time()) - (days or DEFAULT_FIRST_RUN_DAYS) * 86400
    scans = {k: v for k, v in _state().get("scans", {}).items() if v}
    oldest = min([floor, *scans.values()])      # before this, no repo can want it: don't open it
    by_cwd, roots = {}, {}                      # roots: a dict used as an ordered set
    warn = lambda e: print(f"warning: skipped while listing projects: {e}", file=sys.stderr)
    for t, mtime in _transcripts(proj.iterdir(), warn):
        if mtime < oldest:
            continue
        try:
            cwd = _cwd_of(t)
        except OSError as e:
            warn(e); continue
        if not cwd:
            continue
        if cwd not in by_cwd:
            by_cwd[cwd] = _root_of(cwd)
        root = by_cwd[cwd]
        if root and mtime >= min(floor, scans.get(root, floor)):
            roots[root] = True
    for r in roots:
        print(r)

def selfcheck():
    d = tempfile.mkdtemp()
    global HOME, STATE
    HOME = Path(d); STATE = HOME / "state.json"
    cmd_new_transcripts(days=1)          # must not error
    cmd_commit_scan()
    wk = _watermark_key()
    t1 = _state().get("scans", {}).get(wk)
    assert t1, "watermark not set"
    cmd_new_transcripts(days=1)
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
    cmd_candidate("demo-skill", ["s1"])
    assert _state()["skill_candidates"]["demo-skill"]["sessions"] == ["s1"]
    cmd_candidate("demo-skill", ["s1", "s2"])
    st = _state(); assert st["skill_candidates"]["demo-skill"]["sessions"] == ["s1", "s2"], "session dedup"
    # not ready yet: only 2 sessions, span 0
    st["skill_candidates"]["demo-skill"]["first_seen"] -= (MIN_CANDIDATE_SPAN_DAYS + 1) * 86400
    STATE.write_text(json.dumps(st))
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        cmd_candidate("demo-skill", ["s3"])   # now 3 sessions + aged span
    assert json.loads(buf.getvalue())["ready"] is True, "candidate should be ready after sessions+span"
    with contextlib.redirect_stdout(io.StringIO()):
        cmd_candidate("demo-skill", filed=True)
    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
        cmd_candidate("demo-skill", ["s4"])
    assert json.loads(buf2.getvalue())["ready"] is False, "filed candidate must not re-ready"
    # approval gate: gh-issue without --yes must never issue a write call
    global _gh
    real_gh, real_which, calls = _gh, shutil.which, []
    def fake_gh(args, repo=None):
        calls.append(args[:2])
        if args[:2] == ["repo", "view"]:
            return 0, '{"nameWithOwner": "o/r", "visibility": "PRIVATE", "url": "https://github.com/o/r"}', ""
        if args[:2] == ["issue", "list"]: return 0, "[]", ""
        if args[:2] == ["issue", "create"]: return 0, "https://github.com/o/r/issues/7", ""
        return 0, "", ""
    _gh, shutil.which = fake_gh, (lambda _: "/bin/gh")
    body = Path(d) / "drafts" / "body.md"; body.parent.mkdir(); body.write_text("b")
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_gh_issue("t", str(body))
        assert json.loads(buf.getvalue())["draft"] is True, "no --yes should be a draft"
        assert not [c for c in calls if c[1] in ("create",)], "wrote to GitHub without --yes"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_gh_issue("t", str(body), yes=True)
        assert json.loads(buf.getvalue())["number"] == 7, "--yes should file"
    finally:
        _gh, shutil.which = real_gh, real_which
    print("selfcheck ok")

class _Parser(argparse.ArgumentParser):
    def error(self, message):
        """Bad arguments get a JSON error like every other failure, plus rc 2."""
        print(json.dumps({"error": f"{self.prog}: {message}"}))
        sys.exit(2)

def _positive_int(s):
    n = int(s)
    if n < 1:
        raise ValueError(s)
    return n
_positive_int.__name__ = "positive integer"     # argparse puts this in its error message

def _nonempty(s):
    if not s.strip():
        raise ValueError(s)
    return s
_nonempty.__name__ = "non-empty value"

def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):      # titles aren't ASCII; the locale may not be UTF-8
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = _Parser(prog="hindsight.py", allow_abbrev=False)
    sub = p.add_subparsers(dest="cmd", required=True)
    def cmd(name, fn):
        c = sub.add_parser(name, allow_abbrev=False)
        c.set_defaults(fn=fn)
        return c
    cmd("new-transcripts", cmd_new_transcripts).add_argument("days", nargs="?", type=_positive_int)
    cmd("list-projects", cmd_list_projects).add_argument("days", nargs="?", type=_positive_int)
    cmd("memory-path", cmd_memory_path)
    cmd("memory-titles", cmd_memory_titles)
    cmd("report-path", cmd_report_path).add_argument("date", nargs="?", type=_report_date)
    c = cmd("gh-issue", cmd_gh_issue)
    c.add_argument("--title", required=True, type=_nonempty)
    c.add_argument("--body-file", help="file in <HINDSIGHT_HOME>/drafts/, or - for stdin (default)")
    c.add_argument("--repo", help="owner/name; default is cwd's remote")
    c.add_argument("--yes", action="store_true", help="actually file it; without this it's a preview")
    c.add_argument("--allow-public", action="store_true",
                   help="with --yes: the user approved filing this draft in a more visible repo")
    c = cmd("candidate", cmd_candidate)
    c.add_argument("--key", required=True, type=_nonempty)
    c.add_argument("--session", dest="sessions", action="append", default=[])
    c.add_argument("--filed", action="store_true")
    cmd("prune", cmd_prune).add_argument("cap", nargs="?", type=_positive_int)
    cmd("commit-scan", cmd_commit_scan)
    cmd("selfcheck", selfcheck)
    args = vars(p.parse_args(argv))
    args.pop("cmd")
    try:
        args.pop("fn")(**args)
    except OSError as e:                        # unwritable dir, full disk, ...
        print(json.dumps({"error": str(e)}))
        sys.exit(1)

if __name__ == "__main__":
    main()
