# Design notes: Drive organizer

From a December 2026 survey of file organizers, Drive duplicate finders and the Drive API
documentation, plus the user's earlier Drive reorganization (numbered folder tree, move logs,
duplicate passes classified EXACT / SUBSET / OVERLAP).

## Ideas adopted
| Idea | Source pattern |
|---|---|
| Read-only inventory before anything else | every careful organizer; makes analysis repeatable |
| Run id on every move and undo by run | Drive organizer projects with one-action undo |
| Journal the move before making it | append-only journal designs; an interrupted run is visible |
| Duplicates moved aside, never deleted; same hash with different size is not a match | duplicate tools that mirror into a review folder |
| Rules first (type, extension, name), model only for leftovers, fixed destination tree | AI organizers that work; avoids invented folders |
| Low confidence stays in the inbox with a reason, not in a Misc folder | Johnny.Decimal-style "inbox per area" practice |
| Log folders the run creates | Google's own move suggestions do not undo created folders |
| Sensitive paths never go to a model | privacy practice in local-first organizers |

## Drive facts that shape a run (verify against current docs before relying on numbers)
- Google Docs, Sheets and Slides have no checksum, so they can only be "possible" duplicates.
- A file has one parent folder; a second location needs a shortcut.
- Trashed files still count toward storage and are purged after 30 days; permanent delete cannot
  be undone. This skill does neither.
- Integrations are often limited to files they created. Check move capability per file and expect
  to hand some moves back to the user.
- Write rates are limited; small batches with a pause on rate-limit errors are enough.
- Prefer moves to copies: copies count toward daily upload limits and create new duplicates.

## Known limits
- Near-duplicate images (resized or re-encoded photos) need perceptual hashing, which is not in the
  script; exact copies and version-style names are covered.
- Folder overlap uses checksums, so folders of Google-native files are not compared.
- The starter rules use a numbered tree (`10_Finance`, `70_School`, ...); rewrite destinations to
  the user's real folders before the first run.
