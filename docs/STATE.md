# State

**Updated:** 2026-11-25, by /os-init.
Rewrite this file at the end of every session. Keep it short: it is read at the start of every session.

## Live right now

| | State |
|---|---|
| SayKey v1.0.0 | Tagged `v1.0.0` on GitHub (`sixfiguredev0/SayKey`). Zip built locally with `tools/build_exe.py` (checked 2026-11-25). |
| Polish + settings menu | In progress in another folder `{{to confirm: which folder, and is it a clone of this repo?}}`. |

## Code

| Branch | What | Released? |
|---|---|---|
| `main` | SayKey 1.0: hotkey dictation (Deepgram nova-3, Whisper fallback) | `v1.0.0` |

## Backlog (in order): see [`ROADMAP.md`](ROADMAP.md)

1. P1 `release/ci`: GitHub Actions builds the release zip on tag push.
2. P2 `ui/settings`: settings menu, configurable hotkey `{{to confirm: or does this stay in the other folder?}}`

## Open questions for Yasen

- Where does the settings-menu work live, and how does it come back into this repo?
- Is SayKey for you only, or for other users too?

## Known issues and risks

- v1.0.0 was built on the PC, not from GitHub (against the release rule, see D-002).
- Parallel work in another folder can make this STATE stale.

## Recent sessions (last 5)

- 2026-11-25: claudeos (then named session-os) set up (/os-init), no session log.
