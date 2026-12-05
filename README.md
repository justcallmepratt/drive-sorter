# Drive Sorter

A Claude skill and a Python helper that organize Google Drive and find duplicates, safely and
reversibly. Moves only, with approval first and a journal of every move. Never deletes.

[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)

## Data and privacy

- **What it reads:** file metadata through Claude's Google Drive connector (name, type, size,
  checksum, folder, dates). File contents are opened only when metadata cannot settle where a
  non-sensitive file belongs.
- **What it changes:** it moves files between folders and creates folders the approved plan names.
  There is no step that deletes, trashes, shares or edits a file.
- **Sensitive documents** (finance, tax, medical, legal, government, identity, insurance, payroll)
  are never filed automatically and never handed to a background agent. They go on a review list.
- **What goes to Claude:** file names and folder paths, because Claude is doing the organizing.
- **What it stores:** an inventory, a move plan, a duplicates report, rules and a journal, as local
  files. They name your files, so they are git-ignored.

## What and why

No existing tool was found that does this whole job well (survey, December 2026), so this combines
the habits the better ones share: a read-only inventory first, predictable rules before any model,
a journal entry before each move so any run can be undone by its id, and duplicates listed for a
person to review.

| Step | Who does it |
|---|---|
| List files into an inventory | Claude, through the Drive connector |
| Find exact duplicates, version chains and overlapping folders | script (`dupes`) |
| Apply filing rules to inbox folders; hold back sensitive files | script (`classify`) |
| Decide the leftovers; show the plan and wait for approval | Claude and you |
| Journal, move, confirm | Claude, with script (`log`) |
| Report a run or print its undo plan | script (`summary`, `undo`) |

**Status:** the helper script has unit tests. The skill has not been run against a live Drive yet.

## Quick start

```sh
S=skill/drive-organizer/scripts/drive_tool.py
python3 $S classify --rules drive_rules.json --init      # starter rules; edit destinations to your folders
python3 $S dupes drive_inventory.jsonl --out duplicates.csv --folders folder_overlap.csv --inbox 99_Inbox
python3 $S classify drive_inventory.jsonl --rules drive_rules.json --out move_plan.csv
python3 $S undo drive_journal.jsonl --run 2026-12-05a
```

The inventory is one JSON object per line: `id, name, mimeType, size, md5Checksum, path,
modifiedTime, createdTime, canMove`.

With Claude: package `skill/drive-organizer` as a `.skill` file and add it, or open this repo in
Claude Code and ask it to follow `skill/drive-organizer/SKILL.md`.

## Run it locally

Needs Python 3.11 or later (CI uses 3.12) and `make`; nothing to install.

```sh
make verify   # the same check CI runs
make help     # list targets
```

## Testing and quality

```sh
make verify
```

Five unit tests cover version-name cleaning, duplicate clusters and keeper choice, folder overlap,
sensitive-file handling and the journal's undo plan. CI ([`tests.yml`](.github/workflows/tests.yml))
runs them on every push and pull request. Python standard library only; no dependencies.

## Architecture

Claude reads and moves files through its Google Drive connector; the standard-library Python script `drive_tool.py` does the deterministic work on local files (`dupes`, `classify`, `log`, `summary`, `undo`). Every move is journalled before it happens, so any run can be undone by its id. `SKILL.md` sets the order: inventory, rules, Claude's judgement on the leftovers, your approval, then moves.


| Feature | File |
|---|---|
| Workflow Claude follows | [`SKILL.md`](skill/drive-organizer/SKILL.md) |
| Duplicates, rules, journal, undo | [`drive_tool.py`](skill/drive-organizer/scripts/drive_tool.py) |
| Brief for one background agent | [`agent-brief.md`](skill/drive-organizer/references/agent-brief.md) |
| Why it is built this way, and Drive limits | [`design-notes.md`](skill/drive-organizer/references/design-notes.md) |

## Limitations and what's next

- Not yet run on a live Drive.
- Google Docs, Sheets and Slides have no checksum, so they are only ever "possible" duplicates.
- Resized or re-encoded photos are not detected; exact copies and version-style names are.
- Connectors often cannot move files they did not create; those moves are handed back to you.
- The starter rules assume a numbered folder tree; rewrite the destinations before the first run.

## Licence

MIT. See [LICENSE](LICENSE).
