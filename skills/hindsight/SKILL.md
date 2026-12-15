---
name: hindsight
description: >-
  Harvests the durable learnings from your recent work sessions and writes them
  where you will see them again, mining the transcripts for decisions and their
  reasons, traps and inefficiencies, open tasks, references, and patterns worth
  turning into conventions, then producing a dated report and prepending the
  project-specific keepers to MEMORY.md. Use it whenever you say "hindsight",
  "what did we learn", "session debrief", or "what should I remember from this",
  or at the end of a substantial session. It drafts GitHub issues for the
  actionable findings and files them only after you approve each one (or when
  you have explicitly opted in to unattended filing), while staying read-only
  against your skills.
---

# hindsight

Sessions generate knowledge that evaporates: a decision and the reason behind
it, a trap you won't remember next month, a task you punted, a doc you had to
hunt down. It's all sitting in your transcripts. hindsight reads them back,
keeps only what's durable and project-specific, and writes it where you'll
actually see it again — a dated report plus a prepend to MEMORY.md.

**Why a scan, not a live hook:** observation is re-reading transcripts under
`~/.claude/projects/`, not a per-session hook. One moving part, zero overhead
on normal sessions, and it sees across many sessions so it can tell a one-off
from a *pattern* — which is the whole point of a learning.

**Why it doesn't edit skills:** a report is read-only and safe to just write.
When a learning implies a skill should change, hindsight *recommends* it (and
which skill); use the **skill-creator** skill to actually make the edit. Keep
the two jobs separate.

## The pieces

- **Report** — `~/Code/agent-os/entries/report-<date>.md`, the full write-up and
  the complete historical record (append-only; never deduped). Get the exact path
  (and auto-create the dir) from `python3 <skill-dir>/hindsight.py report-path <date>`. **Every run
  writes one**, to that canonical filename with no suffix — see Run-it step 3.
- **GitHub issues** — actionable findings (Skill Improvements, Potential Skills,
  Script Extractions) are **drafted** as issues for the **current repo**. Nothing
  is filed until the user approves it (see **Approval**); approved issues are
  labeled `hindsight` and their number/URL is stamped back into the report entry.
  Dedup is by exact title, so re-runs never double-file.
- **MEMORY.md** — the project memory index (the one in your context). Durable
  learnings get **prepended** inside a fenced region marked
  `<!-- hindsight:start -->` … `<!-- hindsight:end -->`. Only that region is
  ever pruned; the curated `- [Title](file.md)` pointers below it are untouched.
- **Archive** — `MEMORY.archive.md` beside MEMORY.md; `prune` moves the oldest
  entries here once MEMORY.md crosses the byte cap, so nothing is lost.
- **Watermark** — `state.json` holds `last_scan` so each run only reads
  transcripts newer than the last scan, hard-capped to the last 3 days.
- **`hindsight.py`** — the deterministic parts: which transcripts are new
  (scoped, filtered, time-bounded), rolling the watermark, the candidate ledger,
  and pruning MEMORY.md. All judgment stays with the model.
  Always run it as `python3 <skill-dir>/hindsight.py <command>`, where
  `<skill-dir>` is the directory holding this SKILL.md. Don't call a bare
  `hindsight.py`: it isn't on PATH.
- **`reference/speckit.md`** — how spec-kit presets/extensions/templates/commands
  compose, so speckit findings (routed to `speckit-squads`) name the layer that
  actually owns the behavior instead of a generated copy.

## Scope of the scan (handled by the script)

`python3 <skill-dir>/hindsight.py new-transcripts` already applies three bounds so you don't have to:

- **This project only** — the main repo's transcript dir **plus its
  `<repo>.worktrees/*` dirs**, resolved from the canonical repo root (works from
  a worktree too). Other projects' sessions are excluded, so their learnings
  never bleed into this project's memory. Run hindsight from each project to
  cover it.
- **No subagent noise** — `*/subagents/*.jsonl` are skipped; they're low-signal
  and inflate counts.
- **Last 3 days, hard cap** — never looks back further than 3 days, even on the
  first run, and skips sessions already scanned.

## What to scan for

Read the new transcripts and pull **only what's actually relevant** into these
categories. Omit a category entirely if it's empty — never pad.

- **Decisions** — a choice made and *why* (the why is the durable part). "Chose
  launchd over cron because cloud sandboxes can't read local transcripts."
- **Learnings / Inefficiencies** — a trap, a gotcha, a repeated slow path, a
  thing that surprised you. This is the heart of it.
- **Open Tasks** — things explicitly punted or left unfinished, with enough
  context to resume.
- **References** — a URL, file path, dashboard, ticket, or command that was
  hard to find and will be wanted again.
- **Patterns & Anti-patterns** — a recurring good/bad shape across the session
  that's worth promoting to a convention or a rule (state the convention).
- **Potential Skills** — a repeated manual workflow that no skill covers →
  recommend a new skill (proposed name + one-line job). Filing an issue for one
  is **recurrence-gated**: it must show up consistently across sessions and weeks
  before it earns a tracker entry (see **The recurrence gate**). A single
  occurrence is a report note, not an issue.
- **Script Extractions** — a *deterministic* stretch the model is doing by hand
  inside an existing skill or workflow, that a script could do faster and more
  reliably. This is the same move that produced `hindsight.py`: the mechanical
  part (parsing, filtering, path resolution, formatting, counting, batch file
  edits) becomes a script call; the judgment stays with the model. Flag it when
  the model burns tokens or turns on work that has one correct output for a
  given input — no interpretation required. Recommend: which skill/workflow, the
  exact deterministic step, and a one-line script spec (name + inputs →
  output). See **"What makes a step extractable"** below for the test.
- **Skill Improvements** — for each **skill or slash-command that was actually
  invoked** in the scanned sessions, whether it did its job cleanly or fought the
  operator. Where it fought, recommend a concrete fix to *that* skill. This is
  distinct from **Potential Skills** (a NEW skill for an uncovered workflow) and
  **Script Extractions** (a deterministic step → script): here the skill exists
  and ran, and could run better. Like Potential Skills, filing an issue is
  **recurrence-gated** — the same friction must recur across sessions and weeks
  before it's worth a tracker entry; a single rough run stays a report note. See
  **"Scanning invoked skills"** below for how to find them and frame each
  recommendation.
- **Parallelization Opportunities** — a *kind of Skill Improvement* focused on
  one axis: where a skill or workflow ran **serially** work that independent
  **subagents** could have done concurrently. Scan the invoked skills for a
  sequential stretch with no data dependency between its steps — a fan-out that
  wasn't fanned out: N files/campaigns/dimensions/sources processed one-by-one,
  a multi-part review or audit done in a single pass, repeated "do X for each Y"
  loops the model walked serially. For each, recommend how to restructure the
  skill so a coordinator dispatches parallel subagents (one per independent unit)
  and aggregates their results — name the exact serial step, the unit to fan out
  on, and the expected win (wall-clock saved, more units covered per run). Only
  flag it when the units are genuinely independent (order-free, no shared mutable
  state); a step whose output feeds the next is NOT parallelizable. Compare
  against skills that already do this well (e.g. `speckit-review-review` dispatches
  one review agent per aspect) so the recommendation matches a proven shape. This
  is filed like a Skill Improvement (same actionable framing, same
  **recurrence-gated** issue rule — use a `parallelize:<skill>` candidate key).

## Scanning invoked skills

Skill Improvements is grounded in what actually ran, not speculation. Find the
invoked skills, then judge each against the friction you observed.

1. **Enumerate what ran.** In the transcripts, invoked skills show up as
   `[tool:Skill]` uses, `<command-name>/x</command-name>` tags, and the
   `Base directory for this skill: …/skills/<name>` header each skill prints on
   entry. Build the set of skills/commands exercised this scan.
2. **Judge each against observed friction.** Only recommend a change when the
   session shows evidence the skill misbehaved — repeated retries against its
   own gate, a step it told you to do that failed, guidance that was missing so
   you improvised, a gate that *should* have fired but didn't, or output that
   contradicted the skill's stated contract. A skill that ran clean earns no
   entry — do not manufacture improvements.
3. **Verify before recommending.** Prefer to open the skill's `SKILL.md` (or its
   preset/composed command file) and confirm the gap is real in the current text
   — not already handled, not a stale-composition artifact. Quote the offending
   or missing line where you can.
4. **Frame each recommendation to be actionable**, in this shape:
   - **Skill/command** — the exact name and the file that owns the behavior.
   - **Observed** — what happened in the session (with a quote or turn count).
   - **Change** — the precise edit (add rule X here / recompose gate Y / fix step
     Z), specific enough that skill-creator can apply it without re-deriving.
   - **Payoff** — what it saves next time (cycles, a silent-failure class closed).
   - **Confidence** — high / medium / low that the change generalizes.

**Boundary — hindsight recommends, it never edits other skills.** Applying a
Skill Improvement is a **skill-creator** job; hindsight only names the target,
the change, and the payoff. (Editing hindsight's *own* files is fine.) When an
improvement points at a preset/composed command rather than a hand-authored
skill, say so — the fix belongs in the preset source or the composition step,
not a copy that gets regenerated. For speckit specifically, use
[`reference/speckit.md`](reference/speckit.md) to name the exact layer (preset
`provides`/strategy, `.specify/` script, or extension manifest).

## Be specific

A learning is only worth keeping if a future reader can act on it. Anchor every
entry to the concrete thing — the file, the flag, the command, the reason.

- Useful: "Avoid relative imports in `/utils` — the build step resolves them
  incorrectly."
- Useless: "Be careful with imports."

## What makes a step extractable

Only flag a **Script Extraction** when the step passes all four — otherwise
you'll recommend scripting something that actually needed a model.

1. **Deterministic** — same input always yields the same correct output. Sorting
   transcripts, resolving a repo root, tallying counts, reformatting a block,
   rewriting a fenced region: yes. Deciding *whether* a learning is durable: no,
   that's judgment.
2. **Recurring** — you saw it more than once, or it's built into a skill's
   every run. A one-off shell incantation isn't worth a script.
3. **Costly by hand** — it eats tokens, turns, or is error-prone when the model
   does it (multi-file edits, exact string surgery, arithmetic). If it's one
   cheap tool call, leave it.
4. **Stable interface** — the inputs and output can be named crisply. If you
   can't write the `name + inputs → output` line, it's not ready to extract.

For each hit, write the recommendation so it's actionable: the owning
skill/workflow, the precise step, the proposed script signature, and the payoff
(what's saved per run). Extraction is a **skill-creator** job — hindsight only
names the candidate; it never writes the script itself.

## Filing issues

Three categories are actionable enough to belong in an issue tracker, so
hindsight drafts them as GitHub issues, filed only with approval: **Skill Improvements**, **Potential
Skills**, and **Script Extractions**. The other categories (Decisions,
Learnings, Open Tasks, References, Patterns) stay in the report/MEMORY.md — they
are memory, not tracked work.

- **What to file, and when** — two tiers:
  - **Immediate — Script Extractions.** One concrete deterministic step in
    existing code; draft right away (skip a `low`-confidence one not worth an entry).
  - **Recurrence-gated — Potential Skills, Skill Improvements, AND
    Parallelization Opportunities.** Suggesting a new skill, a change to an
    existing one, or a serial→parallel restructuring is cheap to over-do and
    annoying to get wrong, so these must be seen *consistently over time* before
    they earn an issue. Every run, record the sighting with `python3 <skill-dir>/hindsight.py
    candidate` (below);
    only draft when it reports `ready`. Do not file a one-off suggestion, however
    tempting — a single friction event is a report/MEMORY note, not an issue yet.
  Never file the memory-only categories (Decisions, Learnings, Open Tasks,
  References, Patterns).
- **Already fixed → don't file.** Transcripts lag the repo: the friction a
  session shows may already be fixed by a later commit, or by work done in that
  same session. Before filing, verify the finding still holds **at HEAD**:
  read the file/skill the finding names and confirm the gap is really there, and
  check what landed since the session with
  `git log --oneline --since=<session date> -- <path>`. If it's fixed, it's a
  report note ("fixed in <sha>"), not an issue. Same for a finding whose issue
  already exists and is **closed** — `gh-issue` dedups across open *and* closed
  issues and returns the closed one; stamp that number in the report and move
  on. Never reword a title to get around the dedup hit.
- **Where** — the **current repo** (resolved from its git remote), with one
  standing exception:
  - **Anything speckit → `imosquera/speckit-squads`.** Any finding about the
    speckit workflow suite (the `speckit-*` skills/commands, the `spec-minimal` /
    `constitution-audit` presets, `.specify/` scripts, or the constitution) is
    filed there via `--repo imosquera/speckit-squads`, no matter which project
    was being scanned — that's where speckit itself is developed. **Before writing
    the recommendation, read [`reference/speckit.md`](reference/speckit.md)** — it
    maps the preset/extension/template/command architecture so the fix targets the
    right layer (a command under `.claude/commands/` or a `.composed/` file is
    *generated*; the real fix is the preset source and its composition strategy,
    or the extension manifest — not the regenerated copy).
  - Otherwise the current repo. In the nightly cross-project run each repo is
    handled in its own working dir, so non-speckit issues land in the right
    tracker. Pass `--repo owner/name` for any other finding that plainly belongs
    elsewhere.
- **How** — write the body to a file (or pipe on stdin) and call:

  ```
  python3 <skill-dir>/hindsight.py gh-issue --title "<finding title>" --body-file <path>
  ```

  Without `--yes` this is a **read-only preview**: it prefixes the title with
  `[hindsight] `, **dedups by exact title** (an existing issue, open or closed,
  comes back as `{"number", "url", "existing": true, "repo"}`), and otherwise
  prints `{"draft": true, "title", "repo"}` — it creates nothing. Only with
  `--yes` does it ensure the `hindsight` label and create the issue, printing
  `{"number", "url", "existing": false, "repo"}`. It **fails soft** — if `gh` is
  missing/unauthed or there's no remote, it prints `{"error": ...}` and the scan
  continues rather than aborting.
- **Approval** — creating an issue is an outward-facing write, so it needs a
  per-issue yes:
  - **Interactive run** — preview every candidate first, then show the user the
    drafts (title, target repo, one-line body summary) and ask which to file
    (AskUserQuestion, multi-select). Re-run `gh-issue … --yes` **only** for the
    ones they pick. Declined drafts stay in the report as `Issue: proposed
    (not filed)`; don't mark their candidate `--filed`.
  - **Unattended run** (launchd/nightly, nobody to ask) — **never pass `--yes`**
    unless the environment has `HINDSIGHT_AUTO_FILE=1`, the user's explicit
    opt-in to unattended filing. Without it, leave every draft in the report as
    `Issue: proposed (not filed)` with its full title and body, so the user can
    file it on their next interactive run.
- **Keep bodies safe to publish** — an issue leaves the machine and may be
  public. Quote only the minimal line needed; never paste secrets, tokens,
  credentials, personal data, or long transcript excerpts into a body.
- **Stamp the ID back** — take the returned `number`/`url` and add an
  `Issue:` line to that finding's entry in the report (see Entry format), so the
  report and the tracker stay cross-linked.

Give each issue body enough to act on: the observation with a quote or turn
count, the concrete change, and the payoff — the same substance the report entry
carries.

### The recurrence gate (Potential Skills + Skill Improvements + Parallelization)

A persistent ledger in `state.json` tracks each suggestion across runs so a
pattern must prove itself before it becomes an issue. It composes with the
3-day scan window: each nightly run records one more sighting, and promotion
happens weeks later once the pattern has held up.

Every run, for each Potential Skill, Skill Improvement, or Parallelization
Opportunity finding:

```
python3 <skill-dir>/hindsight.py candidate --key <slug> --session <session-id> [--session <id> ...]
```

- **Key** — a stable slug you reuse for the same idea every run, namespaced by
  kind so they never collide: `skill:<name>` for a proposed skill,
  `improve:<skill>` for an improvement, `parallelize:<skill>` for a
  serial→parallel restructuring (e.g. `skill:domain-availability`,
  `improve:ads-audit`, `parallelize:ads-audit`). Pass the transcript session
  id(s) the pattern appeared in this run; the ledger counts **distinct
  sessions**, so re-scanning the same session doesn't inflate it.
- **Read `ready`** from the printed JSON (`{sessions, span_days, ready, ...}`).
  It's true only after **≥ 3 distinct sessions** and **≥ 3 days** since first
  noticed. If `ready` is false, leave it in the report/MEMORY with its current
  count ("seen in 2 sessions over 6 days") and file nothing.
- **When `ready` is true**, draft the issue (with the speckit routing rule above);
  once it is actually filed (approved, `--yes`), call `python3 <skill-dir>/hindsight.py candidate --key <slug> --filed` so it isn't re-filed on
  later runs. Span is measured from when hindsight first noticed it, so nothing
  is ever ready on its first sighting — that's the point.

Candidates that stop recurring age out of the ledger automatically.

## Do not add

- Observations already captured in the target file (read it first).
- General best practices — only project-specific learnings earn a spot.
- Redundant restatements of existing entries.
- Anything the repo already records (a `.nvmrc` version, a documented doc-id
  schema, git history) — the memory system already warns against this.

## Memory-type convention

If a learning is promoted to its own memory file (the frontmatter format), reuse
the memory system's existing `type` values — `user | feedback | project |
reference` — rather than inventing a `learning` type. A durable learning is
almost always a `project` fact or `feedback`; a hunted-down URL/path/issue is a
`reference`. Inventing new types silently breaks recall, which keys off the
known set.

## Entry format

Both the report entries and the MEMORY.md prepends use this shape:

```
**[Date] — [Task type]**
- Observation: [what you noticed]
- Action: [what to do or avoid going forward]
- Confidence: [high / medium / low]
- Issue: [#123 or the issue URL if filed; "proposed (not filed)" if drafted]
```

The `Issue:` line appears only on the three actionable categories that get
filed (Skill Improvements, Potential Skills, Script Extractions), carrying the
number/URL returned by `gh-issue`, or `proposed (not filed)` for a draft awaiting
approval. Memory-only entries omit it.

`Confidence` reflects how sure you are the learning generalizes — a one-off you
suspect matters is `low`; a pattern seen three times is `high`.

## Run it

1. `python3 <skill-dir>/hindsight.py new-transcripts` → transcript paths to read (first run is
   bounded to the last 3 days automatically; pass a day count to widen).
2. Read them; extract per the categories above, applying "Be specific" and
   "Do not add." Prefer evidence you can quote.
3. **Always write the report — this step is never skipped.** Write it to the
   **exact** path from `python3 <skill-dir>/hindsight.py report-path <date>`
   (`~/Code/agent-os/entries/report-<date>.md`; the command creates the dir),
   one section per non-empty category, entries in the format above. Non-negotiable
   rules:
   - **Every run produces an agent-os entry.** Even when a report already exists
     nearby (a prior in-session run, the `skill-learnings/` dir, etc.) or every
     category is empty, still write it. An empty-but-dated report is the proof the
     scan ran and what it covered — do not defer to an existing file instead.
   - **Use the canonical filename verbatim — no suffixes.** Write to
     `report-<date>.md` exactly as `report-path` returns it; never add a
     `-<label>` suffix (`report-<date>-leaddrop-review.md` fragments the day's
     record across files). One canonical file per date.
   - **If that file already exists, append** a new dated, labeled section to it
     (e.g. `## Run <time> — <scope>`) rather than overwriting or forking a new
     file — so multiple runs on the same day accumulate in one place.
4. **Draft, then file approved issues** per the two tiers and the **Approval**
   rule in **Filing issues**, after checking each candidate finding still holds
   at HEAD (**Already fixed → don't file**):
   - **Script Extractions** are drafted immediately.
   - **Potential Skills** and **Skill Improvements** first record a sighting with
     `python3 <skill-dir>/hindsight.py candidate --key <slug> --session <id>` and are drafted **only if** it
     reports `ready` (≥3 sessions, ≥3 days); once filed, mark it `--filed`.
     Otherwise leave it in the report with its running count.
   To preview, write the body to a file and call `python3 <skill-dir>/hindsight.py gh-issue --title "…"
   --body-file …` — adding `--repo imosquera/speckit-squads` for any speckit
   finding. Get approval (interactive) or check `HINDSIGHT_AUTO_FILE=1`
   (unattended), then repeat the call with `--yes` for each approved draft. Add
   the `Issue:` line to that entry in the report (number/URL, or `proposed (not
   filed)`). If the call returns `{"error": …}` (no `gh`, no remote), note it in
   the report and carry on.
5. **Prepend** the durable, project-specific learnings to the top of the
   canonical MEMORY.md — get its path from `python3 <skill-dir>/hindsight.py memory-path`, which
   resolves the **main** repo's memory even when cwd is a linked worktree (a
   worktree has its own throwaway memory dir; writing there fragments
   learnings). Only prepend entries that clear the "Do not add" bar.
   Unlike the report, MEMORY.md is **deduped, not append-only** — the report is
   the full historical record; MEMORY.md holds only the current, non-redundant set.
   **Dedup is a hard gate (required — never skip it):** run `python3 <skill-dir>/hindsight.py
   memory-titles` **before writing** — it lists the date-stripped titles already
   present in **both** MEMORY.md and `MEMORY.archive.md`. Then, for every
   candidate:
   - **Drop it** if it restates an existing entry, even loosely — dedup on the
     *substance* (the Observation/Action), not the date or exact wording. The
     archive is included so you never re-add something already pruned out.
   - **Update in place** (don't add a second near-duplicate) when a candidate
     sharpens or supersedes an existing entry — edit that entry, keep one copy.
   - **Only genuinely new** learnings get prepended. If nothing survives dedup,
     prepend nothing — that's the correct outcome, not a reason to relax the gate.
   (If a learning warrants its own memory file per the memory system's frontmatter
   format, create it in that same memory dir and add the one-line index pointer
   instead.) When prepending, insert **directly after `<!-- hindsight:start -->`**
   so newest stays on top and the fenced region stays intact.
6. `python3 <skill-dir>/hindsight.py prune` — archive the oldest fenced entries to
   `MEMORY.archive.md` if MEMORY.md has grown past the byte cap (~6 KB). Safe to
   run every time; it's a no-op when under budget.
7. `python3 <skill-dir>/hindsight.py commit-scan` — roll the watermark, **only after** a successful
   write, so a failure re-reads rather than skips.
8. Report to the user: the report path, a count per category, and surface the
   **Patterns & Anti-patterns**, **Potential Skills**, **Script Extractions**,
   **Skill Improvements**, and **Parallelization Opportunities** sections inline
   so they can decide what to promote to a convention, build, or hand to
   **skill-creator** to apply. For Skill Improvements and Parallelization
   Opportunities, lead with the highest-confidence fix and name which
   skill/preset owns it.

## Scheduling

The autonomous cadence is a local launchd job (it must run locally to read
`~/.claude/projects/`; cloud routines can't). The default is **nightly across
all projects**: enough runs that a pattern separates from a one-off, and no
project drifts more than a day without a scan.

**Nightly cross-project run.** hindsight stays per-project scoped so learnings
never bleed between repos — the nightly job just runs that scoped flow once per
project. `python3 <skill-dir>/hindsight.py list-projects` prints every git-repo root with transcript
activity in the window (recovered from each transcript's `cwd`, so the lossy
`~/.claude/projects` encoding isn't a problem). The driver iterates those roots,
and **for each** cds into the root and runs the full flow (steps 1–7 in **Run
it**): scan → report → draft issues for *that* repo → prepend memory → prune →
commit. Because each repo is handled in its own working dir, every issue lands in
the correct tracker and each MEMORY.md stays scoped.

The per-project prompt is roughly: "Run hindsight over this repo's transcripts
since the last scan; write the report and prepend durable learnings to
MEMORY.md; draft GitHub issues for Skill Improvements, Potential Skills,
Script Extractions, and Parallelization Opportunities into the report; then
summarize patterns and the proposed issues." Unattended runs don't file: the
drafts wait in the report for an interactive run to approve. To let the nightly
job file without asking, set `HINDSIGHT_AUTO_FILE=1` in the launchd job's
environment — an explicit opt-in, off by default. The nightly wrapper runs that
prompt once per root from `list-projects`.
