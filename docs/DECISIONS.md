# Decisions

This log is append-only. Never edit an old entry: to change one, add a new entry that supersedes it and set the old entry's status to `superseded by D-0xx`.
Format: `## D-0xx: title`, then **Date**, **Status**, **Decision**, **Why**.

## D-001: Project runs on the session-os session system
- **Date:** 2026-11-25. **Status:** active.
- **Decision:** sessions follow the protocol in `CLAUDE.md`: STATE read at start, one workstream per session, `/wrap` at the end.
- **Why:** every new session knows where the project stands without old chat history, and the direction can't drift silently.

## D-002: Releases are tag-deploy from GitHub
- **Date:** 2026-11-25. **Status:** active.
- **Decision:** a release is a git tag; the zip is built from GitHub, not on the PC. v1.0.0 predates this and was built locally.
- **Why:** matches the standing rule that releases never ship straight from the PC.
