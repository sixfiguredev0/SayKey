# Decisions

This log is append-only. Never edit an old entry: to change one, add a new entry that supersedes it and set the old entry's status to `superseded by D-0xx`.
Format: `## D-0xx: title`, then **Date**, **Status**, **Decision**, **Why**.

## D-001: Project runs on the claudeos session system
- **Date:** 2026-11-25. **Status:** active.
- **Decision:** sessions follow the protocol in `CLAUDE.md`: STATE read at start, one workstream per session, `/wrap` at the end.
- **Why:** every new session knows where the project stands without old chat history, and the direction can't drift silently.

## D-002: Releases are tag-deploy from GitHub
- **Date:** 2026-11-25. **Status:** active.
- **Decision:** a release is a git tag; the zip is built from GitHub, not on the PC. v1.0.0 predates this and was built locally.
- **Why:** matches the standing rule that releases never ship straight from the PC.

## D-003: Goal moves from "SayKey 1.x" to "Wispr Flow alternative"
- **Date:** 2026-11-26. **Status:** active.
- **Decision:** DIRECTION's purpose becomes "hold a key, talk, clean text appears at your cursor in any Windows app". For Yasen daily; repo stays private, no public launch. Principles 1 to 4 kept; added 5 (clipboard restored), 6 (every cloud step optional with fallback), 7 (no screen reading, only the foreground app name). Goal: v1 daily driver.
- **Why:** Yasen wants SayKey as his own daily replacement for Wispr Flow. Approved by Yasen in session 2026-11-26.

## D-004: Roadmap for the Wispr alternative
- **Date:** 2026-11-26. **Status:** active.
- **Decision:** v1 (tag v2.0.0) = P1 paste into the focused app, P2 hold-to-talk plus configurable hotkey, P3 personal dictionary and snippets, P4 GitHub Actions release build. v2 = per-app tone, command mode. v3 = streaming, only if latency proves to be the pain point. Release CI moves from first to last in v1; until it lands, SayKey runs from source and nothing is tagged.
- **Why:** inserting at the cursor is the biggest gap to Wispr Flow; CI only matters at the next tag. Approved by Yasen in session 2026-11-26.
