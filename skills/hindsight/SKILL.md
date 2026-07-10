---
name: hindsight
description: >-
  Extracts durable learnings from recent work sessions and writes them to a
  dated report and MEMORY.md. Mines transcripts for decisions, traps, open tasks,
  references, and patterns. Trigger with "hindsight", "what did we learn",
  "session debrief", or "what should I remember". Read-only; recommends skill
  changes but doesn't edit. Use skill-creator to implement recommendations.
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

- **Report** — a `reports/report-<date>.md` file beside the project's MEMORY.md,
  the full write-up and the complete historical record (append-only; never
  deduped). Get the exact path (and auto-create the dir) from `hindsight.py
  report-path <date>`. **Every run writes one**, to that canonical filename with
  no suffix — see Run-it step 3.
  The report is the only output for the actionable findings (Skill Improvements,
  Potential Skills, Script Extractions, Parallelization Opportunities); hindsight
  surfaces them for you to act on but does not file issues.
- **MEMORY.md** — the project memory index (the one in your context). Durable
  learnings get **prepended** inside a fenced region marked
  `<!-- hindsight:start -->` … `<!-- hindsight:end -->`. Only that region is
  ever pruned; the curated `- [Title](file.md)` pointers below it are untouched.
- **Archive** — `MEMORY.archive.md` beside MEMORY.md; `prune` moves the oldest
  entries here once MEMORY.md crosses the byte cap, so nothing is lost.
- **Watermark** — `state.json` holds `last_scan` so each run only reads
  transcripts newer than the last scan, hard-capped to the last 3 days.
- **`hindsight.py`** — the deterministic parts: which transcripts are new
  (scoped, filtered, time-bounded), rolling the watermark, and pruning MEMORY.md.
  All judgment stays with the model.

## Scope of the scan (handled by the script)

`hindsight.py new-transcripts` already applies three bounds so you don't have to:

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
  the streaming parser over loading the whole file because transcripts can exceed
  memory."
- **Learnings / Inefficiencies** — a trap, a gotcha, a repeated slow path, a
  thing that surprised you. This is the heart of it.
- **Open Tasks** — things explicitly punted or left unfinished, with enough
  context to resume.
- **References** — a URL, file path, dashboard, ticket, or command that was
  hard to find and will be wanted again.
- **Patterns & Anti-patterns** — a recurring good/bad shape across the session
  that's worth promoting to a convention or a rule (state the convention).
- **Potential Skills** — a repeated manual workflow that no skill covers →
  recommend a new skill (proposed name + one-line job). Note in the report how
  consistently it recurs (e.g. "seen in 2 sessions over 6 days") so a one-off
  is distinguishable from an entrenched pattern worth building.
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
  and ran, and could run better. Like Potential Skills, note how consistently the
  friction recurs so a single rough run reads differently from a repeated one. See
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
  against skills that already do this well (a coordinator that dispatches one
  agent per aspect) so the recommendation matches a proven shape. Report it like a
  Skill Improvement, with the same actionable framing.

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
   - **Non-zero tool exits are the strongest signal.** When a skill drives a tool
     call (a `Bash` command, a script, an MCP tool) that returns a **non-zero exit
     code**, that broke where the skill was steering. Scan for these directly: a
     command that exited non-zero and was then retried with a different flag,
     path, or quoting; a missing dependency or unset env var the skill assumed;
     an interactive prompt or auth failure the skill didn't guard. For each,
     recommend the concrete fix that makes the breakage **avoidable next time** —
     the skill preflighting the dependency, pinning the exact working invocation,
     adding the flag that worked, or gating the step behind a check — so the same
     command doesn't fail on the next run. Quote the failing command and its exit
     code / error line as the evidence.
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
not a copy that gets regenerated.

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
```

`Confidence` reflects how sure you are the learning generalizes — a one-off you
suspect matters is `low`; a pattern seen three times is `high`.

## Run it

1. `hindsight.py new-transcripts` → transcript paths to read (first run is
   bounded to the last 3 days automatically; pass a day count to widen).
2. Read them; extract per the categories above, applying "Be specific" and
   "Do not add." Prefer evidence you can quote.
3. **Always write the report — this step is never skipped.** Write it to the
   **exact** path from `hindsight.py report-path <date>` (a `reports/` dir beside
   the project's MEMORY.md; the command creates the dir), one section per non-empty
   category, entries in the format above. Non-negotiable rules:
   - **Every run produces a report entry.** Even when a report already exists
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
4. **Prepend** the durable, project-specific learnings to the top of the
   canonical MEMORY.md — get its path from `hindsight.py memory-path`, which
   resolves the **main** repo's memory even when cwd is a linked worktree (a
   worktree has its own throwaway memory dir; writing there fragments
   learnings). Only prepend entries that clear the "Do not add" bar.
   Unlike the report, MEMORY.md is **deduped, not append-only** — the report is
   the full historical record; MEMORY.md holds only the current, non-redundant set.
   **Dedup is a hard gate (required — never skip it):** run `hindsight.py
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
5. `hindsight.py prune` — archive the oldest fenced entries to
   `MEMORY.archive.md` if MEMORY.md has grown past the byte cap (~6 KB). Safe to
   run every time; it's a no-op when under budget.
6. `hindsight.py commit-scan` — roll the watermark, **only after** a successful
   write, so a failure re-reads rather than skips.
7. Report to the user: the report path, a count per category, and surface the
   **Patterns & Anti-patterns**, **Potential Skills**, **Script Extractions**,
   **Skill Improvements**, and **Parallelization Opportunities** sections inline
   so they can decide what to promote to a convention, build, or hand to
   **skill-creator** to apply. For Skill Improvements and Parallelization
   Opportunities, lead with the highest-confidence fix and name which
   skill owns it.
