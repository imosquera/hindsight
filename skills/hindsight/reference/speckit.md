# speckit (spec-kit) architecture — reference for hindsight

Hindsight files speckit findings into `imosquera/speckit-squads`. To recommend a
fix that actually sticks, it has to name the **right layer** — because the copies
that live in a project (`.claude/skills/speckit-*`, or `.claude/commands/…` on
older installs, and `.specify/…/.composed/…`) are
**generated**, and editing them is undone on the next install/regenerate. This
reference is the mental model for that. Authoritative docs:
<https://github.github.io/spec-kit/reference/extensions.html> (and the repo's
`ARCHITECTURE.md`). Verify against the installed version before asserting exact
paths — spec-kit is young and moving. Presets and scripts named below are
examples that may not be installed: check `.specify/presets/` and
`.specify/extensions/` first.

## The three producers of content

- **Core templates** — shipped with spec-kit under `.specify/templates/`. The
  fallback when no preset/extension provides a name; behaves exactly as it did
  before presets existed.
- **Presets** — installed under `.specify/presets/<preset-id>/`, sorted by
  **priority** (lower number = higher precedence). Provide **templates**,
  **commands**, and **scripts**, and can override or compose with lower layers.
- **Extensions** — installed under `.specify/extensions/<ext-id>/`. Provide
  templates and register commands with the installed agent integration; also
  priority-stacked (default priority 10, lower wins).

Project-local one-off overrides live in `.specify/templates/overrides/`.

## Templates resolve at RUNTIME; commands are registered at INSTALL time

This distinction decides where a fix goes.

- **Templates** (what gets produced — specs, plans, constitutions): resolved on
  **every lookup** by walking the stack, top to bottom, first match wins:
  1. `.specify/templates/overrides/` — project-local one-off
  2. `.specify/presets/<id>/templates/` — installed presets, by priority
  3. `.specify/extensions/<id>/templates/` — extension-provided
  4. `.specify/templates/` — core
  Preset files are *copied* into `.specify/presets/<id>/` at install, but nothing
  is merged to one place — the stack is walked live. **A template fix belongs in
  the owning preset's `templates/` (or an override for a true one-off), never in
  a resolved copy.**

- **Commands** (how the LLM produces them — the step-by-step instructions):
  applied at **install time**. A preset's `type: "command"` entries are
  **registered into every detected agent dir** (`.claude/skills/speckit-*/`,
  `.gemini/commands/`, etc.; older Claude installs use `.claude/commands/`) in
  that agent's format (skill, Markdown or TOML with the right argument
  placeholders), and **cleaned up when the preset is removed**.
  **This is the big one for hindsight:** a registered copy
  (`.claude/skills/speckit-*/SKILL.md` or `.claude/commands/…`) is a generated
  artifact. Recommending an edit *there* is wrong — it gets regenerated on the
  next install. The fix belongs in the **preset's command
  source** and/or its **composition entry**.

## Composition strategies (priority + strategy = final text)

Presets override by default; they can instead compose. A preset declares a
`strategy` per template/command; `name` picks which name in the stack to compose
with, `file` points at the content file:

```yaml
provides:
  templates:
    - type: "template"
      name: "spec-template"
      file: "templates/spec-addendum.md"
      strategy: "append"
```

| Strategy            | Effect                                                             |
|---------------------|-------------------------------------------------------------------|
| `replace` (default) | Fully replaces the lower-priority content                         |
| `prepend`           | Content before the resolved lower-priority content (blank-sep)    |
| `append`            | Content after it (blank-sep)                                      |
| `wrap`              | Content has `{CORE_TEMPLATE}` (or `$CORE_SCRIPT`) placeholder replaced with the lower-priority content |

Supported: template & command → replace/prepend/append/wrap; **script → replace
or wrap only**. Multiple composing presets **chain recursively** (e.g. a security
`prepend` + a compliance `append` → security header + core + compliance footer).
Priority controls who wins a `replace` collision (lowest number wins entirely).

## Diagnosing the failure classes hindsight actually sees

- **"The lite/minimal preset didn't govern `/speckit-plan`"** (a composition
  gap): the registered copy (or the preset's `.composed/`) was generated from the wrong/partial set of layers — e.g. the
  plan layer of `spec-minimal` was never stacked in, so its pre/post-flight
  scripts and a mandatory section are missing. **Fix = the preset's `provides`
  composition for that command, then re-install/regenerate.** Not the copy.
- **A gate/verifier rejects legitimate files** (e.g. `verify-minimal-tree.sh`
  failing on a `checklists/` dir): the fix is in the **preset's script**
  (composed via `replace`/`wrap`), or its allowlist config — not the feature dir.
- **A constitution-audit quote/section bug**: if the `constitution-audit` preset
  is installed, the audit is its script under
  `.specify/presets/constitution-audit/scripts/…`; fix it there.
- **Stale composition after `/reload-skills`**: the registered copy drifted from
  the source. Re-derive from the preset source; don't hand-patch the copy.

Rule of thumb: if the file lives in `.claude/skills/speckit-*`,
`.claude/commands/`, `.gemini/commands/`, or a `.composed/` dir, it is
**output**. Trace it back to the preset/extension that produced it and recommend the change there, plus the composition strategy if the
behavior comes from stacking.

## CLI worth naming in a recommendation

Preset/extension management:
```
specify preset search|list|info <id>
specify preset add <id> [--priority N] [--dev ./path]   # --dev installs a local dir
specify preset resolve <template-name>                  # shows which layer a name resolves to
specify preset remove <id>
specify preset catalog list|add <url> --name <n>|remove <n>
specify extension add <id> [--priority N]               # extensions install to .specify/extensions/<id>/
```
Lower `--priority` = higher precedence. `specify preset resolve <name>` is the
fastest way to confirm a fix landed in the winning layer.

Developing/testing a preset change (the loop to suggest in an issue):
```
# edit preset.yml + templates/ + commands/ in the preset source
specify preset add --dev .          # install the local working copy
specify preset resolve spec-template # verify it resolves to your layer
uvx ruff check src/                  # CI enforces this on the spec-kit CLI itself
```
Run the specify CLI from source for fast iteration:
`python -m src.specify_cli --help`, or an editable install (`uv venv && uv pip
install -e .`), or `uvx --from . specify …` / `uvx --from git+…@branch specify …`.

## Extensions: authoring & publishing

When a speckit finding points at an **extension** (a distributable bundle of
commands, vs. a preset that overrides/composes core), the fix or new-skill
proposal follows extension conventions:

Structure:
```
your-extension/
├── extension.yml     # required manifest
├── README.md         # required
├── LICENSE           # required (MIT/Apache-2.0/…)
├── CHANGELOG.md      # recommended
├── commands/         # command markdown files
│   └── command.md
├── config-template.yml
└── docs/
```

`extension.yml` manifest (the key fields):
```yaml
schema_version: "1.0"
extension:
  id: "your-extension"        # lowercase-hyphenated, no underscores/spaces
  name: "Your Extension Name"
  version: "1.0.0"            # strict semver
  description: "One sentence, <100 chars"
  author: "…"
  repository: "https://github.com/…"
  license: "MIT"
requires:
  speckit_version: ">=0.1.0"
provides:
  commands:
    - name: "speckit.your-extension.command"   # namespaced: speckit.<ext>.<cmd>
      file: "commands/command.md"
      description: "…"
tags: ["category", "tool-name"]                # 2-5, lowercase
```

Install / test:
```
specify extension add --dev /path/to/your-extension        # local working copy
specify extension add <name> --from <github-archive-zip-url>
```
Release: tag `vX.Y.Z`, push, cut a GitHub release; the archive URL is
`https://github.com/<org>/<repo>/archive/refs/tags/vX.Y.Z.zip`.

**Publishing to the community catalog goes through an issue, not a PR.** File the
**Extension Submission** issue template (do NOT edit
`extensions/catalog.community.json` directly); a maintainer verifies the entry is
complete, the download URL resolves, and the repo has a valid `extension.yml`,
then adds it. Maintainers do **not** review/audit the code. Review ~3-7 business
days. **Updates** (new version) are filed the same way — a new submission issue
noting it updates an existing entry. So a hindsight recommendation to publish or
bump a speckit extension should say "file an Extension Submission issue," not
"open a PR against the catalog."

## Config & catalogs (for completeness)

- Catalog stack resolution (first match wins): `SPECKIT_PRESET_CATALOG_URL`
  env → project `.specify/preset-catalogs.yml` → user `~/.specify/preset-catalogs.yml`
  → built-in official + community defaults. Extensions use the analogous
  `*-catalogs.yml` / `SPECKIT_CATALOG_URL`.
- `GH_TOKEN`/`GITHUB_TOKEN` is auto-attached to GitHub-domain catalog/ZIP
  requests (needed for private catalogs); non-GitHub URLs are fetched without it.
- Community presets/extensions are unreviewed — read the source before trusting.
