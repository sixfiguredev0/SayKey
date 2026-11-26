# State

**Updated:** 2026-11-26, session "Wispr roadmap" (wrap done by hand, see session log).
Rewrite this file at the end of every session. Keep it short: it is read at the start of every session.

## Live right now

| | State |
|---|---|
| SayKey v1.1.0 | Tagged `v1.1.0` on GitHub (`sixfiguredev0/SayKey`). Zip built locally (`dist/SayKey-1.1.0-windows-x64.zip`), not from GitHub. |
| Goal | Wispr Flow alternative for Yasen's daily use (D-003). Roadmap agreed (D-004). |

## Code

| Branch | What | Released? | Pushed? |
|---|---|---|---|
| `main` | 1.1.0 + claudeos docs + QA audit + new DIRECTION/ROADMAP + P1 brief | `v1.1.0` is the last tag | **no** (local only, waiting for Yasen's OK) |
| `output/paste` | P1, same as `main` so far: scoped in [`P1_PASTE_BRIEF.md`](P1_PASTE_BRIEF.md), no code yet | no | no |
| `ops/session-os` | merged into `main`, can be deleted | n/a | no |

Local `v1.1.0` tag is missing (exists on origin only); `git fetch --tags` fixes it.

## Backlog (in order): see [`ROADMAP.md`](ROADMAP.md)

1. P1 `output/paste`: paste at the cursor of the focused app, non-focus-stealing popup, clipboard restored.
2. P2 `input/hold-to-talk`: hold to talk, tap for hands-free, configurable hotkey.
3. P3 `ai/dictionary`: personal dictionary and snippets; cache ChatGPT model choice.
4. P4 `release/ci`: GitHub Actions release build, then tag v2.0.0.
5. v2: P5 per-app tone, P6 command mode. v3: P7 streaming.
6. Recheck QA audit findings ([`SayKey-QA-2026-11-25.md`](SayKey-QA-2026-11-25.md)): several look fixed in 1.1.0 code (config validation, env key not persisted, atomic save, generic notification), **not verified** finding by finding.

## Open questions for Yasen

- Push `main` and `output/paste` to GitHub?
- `SayKey - codex/` next to this repo is another copy (not git). Keep, or delete?

## Known issues and risks

- v1.0.0 and v1.1.0 were built on the PC, not from GitHub (against D-002). Fixed by P4.
- Deepgram runs on free credits; once they run out it is pay per minute (needs Yasen's OK) or Whisper only.
- Live Deepgram and ChatGPT cleanup, and real-speaker Bulgarian, were not tested by the QA audit.

## Recent sessions (last 5)

- 2026-11-26: [Wispr roadmap](sessions/2026-11-26-wispr-roadmap.md): merged claudeos setup, new DIRECTION and ROADMAP, P1 scoped.
- 2026-11-25: claudeos (then named session-os) set up (/os-init), no session log.
