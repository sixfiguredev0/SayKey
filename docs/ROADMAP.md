# Roadmap

**One phase = one session = one branch.** STATE's backlog follows this order. Tick a phase off when its "done when" holds.
Changing the order is fine; changing what a phase decides about DIRECTION or an active decision needs Yasen's OK.

## Phases

### P1 · `release/ci` (release workflow)
- **Goal:** releases built from GitHub, per D-002.
- **Done when:** pushing a `v*` tag makes GitHub Actions run the tests, build `SayKey-<version>-windows-x64.zip` and attach it to a GitHub release.

### P2 · `ui/settings` (settings menu)
- **Goal:** a settings menu, including a configurable hotkey. `{{to confirm: or does this stay in the other folder?}}`
- **Done when:** the hotkey can be changed and survives a restart, and idle CPU/RAM is unchanged.
