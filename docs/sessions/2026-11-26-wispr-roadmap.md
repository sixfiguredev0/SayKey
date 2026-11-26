# 2026-11-26: Wispr roadmap
**Branch:** `main` (docs), `output/paste` (P1 scope) · **Workstream:** ops/product

## Goal
Turn SayKey into a Wispr Flow alternative Yasen uses daily: inventory, compare, agree on a roadmap and DIRECTION, scope the first phase. No code this session.

## Done
- Found the working tree was `origin/main` v1.1.0 exactly, with `ops/session-os` (v1.0 + docs only) unmerged and `old/` a v1.0 copy. Fast-forwarded `main` to v1.1.0, merged `ops/session-os` (5bd3d14).
- Committed the QA audit `docs/SayKey-QA-2026-11-25.md` (2e4dd9c). Deleted `old/` after checking every file matched the branch or `dist/` (with Yasen's OK).
- DIRECTION rewritten, D-003 and D-004 added, ROADMAP rewritten (86203ae). P1 brief `docs/P1_PASTE_BRIEF.md` (5079770). Branch `output/paste` created. Wrap docs (810ba62, 829311e). `main` and `output/paste` pushed with Yasen's OK; tags fetched.

## Why
- Paste-at-cursor goes first: it is the biggest gap to Wispr Flow (1.1.0 only copies to the clipboard and steals focus).
- Hold-to-talk via polling key state after `WM_HOTKEY`, not a global keyboard hook: keeps idle cost at zero.
- Release CI moved from first to last in v1: it only matters at the next tag; run from source until then.
- Screen-context reading rejected (privacy principle 7).

## Verified
- 46/46 unit tests pass on 1.1.0 (offscreen Qt). Working tree matched a scratchpad backup after the merge.
- Wispr Flow feature list is from model knowledge, **not** re-checked against their site today.
- QA findings were not rechecked one by one.

## Follow-ups
- Delete the merged local branch `ops/session-os`.
- Decide on the `SayKey - codex/` copy.

## System friction
- `/claudeos:wrap` is user-run only (Yasen turned off auto-run on purpose). The session should have asked Yasen to run it instead of wrapping by hand from CLAUDE.md. The SessionStart hook pointed at the SignalDoNikude STATE because the session opened in that folder; /claudeos:wrap then also reads the launch folder's os.json, not the repo actually worked on.
