# hindsight

A Claude Code skill that harvests durable learnings from your recent work
sessions. It mines your transcripts for decisions and the reasoning behind
them, traps and inefficiencies worth avoiding next time, tasks you punted,
references you had to hunt down, and patterns worth turning into conventions.
It also flags gaps where a new skill would help, deterministic steps that
could become a script, and skills that fought you when invoked. The result is
a dated report plus a curated prepend to your project's `MEMORY.md`, so what
you learned this session is still there next session.

## Install

Install with [`skills`](https://www.npmjs.com/package/skills):

```bash
npx skills add imosquera/hindsight
```

This installs the skill at the project level by default. Add `-g` to install
it globally instead, so it's available in every project:

```bash
npx skills add imosquera/hindsight -g
```

Restart Claude Code (or start a new session) so it picks up the skill. Then
trigger it from within a Claude Code session with `/hindsight`, or by saying
things like "what did we learn", "session debrief", or "what should I
remember from this."

## How it works

hindsight is a **scan, not a live hook** — it re-reads transcripts under
`~/.claude/projects/` on demand rather than instrumenting every session. That
keeps normal sessions at zero overhead, and lets it look across many sessions
at once so it can tell a one-off from an actual pattern.

It's split into a deterministic half and a judgment half:

- **`hindsight.py`** handles everything that must be reliable and repeatable:
  finding new transcripts, scoping them to the current repo (plus its
  `<repo>.worktrees/*` and `.claude/worktrees/*` dirs), filtering out subagent
  noise (`*/subagents/*.jsonl`), limiting the lookback window (3 days unless you
  pass a day count), rolling the per-repo watermark (`state.json`) that tracks
  what's already been scanned, redacting and filing issues, and pruning
  `MEMORY.md` once it crosses a ~6 KB byte cap.
- **The model** does the part that isn't mechanical: reading the transcripts
  and deciding what's actually durable and project-specific, sorted into
  Decisions, Learnings/Inefficiencies, Open Tasks, References, and
  Patterns/Anti-patterns — plus meta-findings about your skill setup itself
  (Potential Skills, Script Extractions, Skill Improvements, Parallelization
  Opportunities).

Every completed scan writes a dated `report-<date>.md` — the full, append-only historical
record — to `~/.claude/skill-learnings/reports/`. Set `HINDSIGHT_REPORT_DIR` to
keep reports somewhere else. Durable, deduped learnings are also prepended to your
project's `MEMORY.md` inside a fenced `<!-- hindsight:start -->` /
`<!-- hindsight:end -->` region, so they're loaded into context automatically
in future sessions; the curated links below that region are left untouched.
Dedup runs against both `MEMORY.md` and `MEMORY.archive.md` (where pruned
entries land) so nothing gets re-added after it's aged out.

hindsight is intentionally **read-only with respect to skills**, its own files
included: it recommends changes (which skill, what to fix, why) but never edits them —
that's a job for `skill-creator`. Locally it only writes its reports, issue
drafts, state and memory files.

For actionable findings it drafts GitHub issues, but **files nothing without
approval**: in an interactive session it asks you which drafts to file; in an
unattended (scheduled) run it leaves them in the report as proposed, and your
next interactive run in that repo offers them. To let a
scheduled run file issues on its own, set `HINDSIGHT_AUTO_FILE=1` in that job's
environment.

Issues go to the current repo. To send some findings elsewhere, name the repo when
you run hindsight or add a line to your own `CLAUDE.md`, such as "file hindsight
findings about <tool> in `owner/name`". A scheduled run only ever files to the
current repo. Recognizable secrets, emails, home paths
and session IDs are redacted from every draft, but customer and project names are
not, so read a draft before approving it. If the target is more visible than the repo being
scanned, filing needs your approval of that specific draft; a scheduled run
never does it, even with `HINDSIGHT_AUTO_FILE=1`.
