# Roadmap

**One phase = one session = one branch.** STATE's backlog follows this order. Tick a phase off when its "done when" holds.
Changing the order is fine; changing what a phase decides about DIRECTION or an active decision needs Yasen's OK.
Agreed with Yasen 2026-11-26 (D-004). Target: a Windows Wispr Flow alternative Yasen uses daily.

## Where 1.1.0 stands against Wispr Flow
| Wispr core | SayKey 1.1.0 | Phase |
|---|---|---|
| Text inserted at the cursor in any app | Clipboard + focus-stealing review popup | P1 |
| Hold-to-talk anywhere, tap for hands-free | Toggle only, hotkey hard-coded | P2 |
| AI cleanup (fillers, punctuation, self-corrections) | Yes, via ChatGPT plan, 5 s deadline | done (latency in P3) |
| Personal dictionary, snippets | None | P3 |
| Per-app tone | None | P5 |
| Command mode (edit selected text by voice) | None | P6 |
| Low latency | Batch upload after stop, ~1.4 s for 6.5 s clip | P7 |
| Screen-context awareness | None | never (DIRECTION principle 7) |

## v1: daily driver (tag v2.0.0 after P4)

### P0 · `ops/claudeos` ✅ 2026-11-26
- Merged the claudeos setup branch into the 1.1.0 line, committed the QA audit, removed the redundant `old/` copy.

### P1 · `output/paste` (type into the focused app)
- **Goal:** the transcript lands at the cursor of the app you were in, not only on the clipboard.
- **Scope:** [`P1_PASTE_BRIEF.md`](P1_PASTE_BRIEF.md).
- **Done when:** in Notepad, a Chrome textarea, VS Code and one chat app, Ctrl+Alt+O, talk, Ctrl+Alt+O puts the text at the cursor; the previous clipboard text is back afterwards; focus never leaves the target app; idle CPU stays about 0%.

### P2 · `input/hold-to-talk` (hold, tap, configurable hotkey)
- **Goal:** hold the hotkey to talk, release to insert; a quick tap toggles hands-free.
- **How:** keep `RegisterHotKey`; after `WM_HOTKEY`, poll the key state until release (no global keyboard hook, zero idle cost). Hotkey chosen in Settings.
- **Done when:** hold and tap both work in the P1 apps, the hotkey can be changed and survives a restart, idle CPU/RAM unchanged.

### P3 · `ai/dictionary` (personal dictionary and snippets)
- **Goal:** names and jargon come out right.
- **How:** a word list in Settings, sent as Deepgram `keyterm`, Whisper hotwords and cleanup-prompt context; simple spoken-phrase-to-text replacements. Cache the ChatGPT model choice to drop one round trip per cleanup.
- **Done when:** "Katevski", "SignalDoNikude" and one Bulgarian name are transcribed right in both engines.

### P4 · `release/ci` (release workflow, D-002)
- **Goal:** releases built from GitHub.
- **Done when:** pushing a `v*` tag makes GitHub Actions run the tests, build `SayKey-<version>-windows-x64.zip` and attach it to a GitHub release. Then tag v2.0.0. Until then, run from source (`SayKey.cmd`).

## v2

### P5 · `ai/app-tone` (per-app tone)
- Foreground exe name picks a style line for cleanup (for example Slack casual, Outlook formal). Editable map in Settings.

### P6 · `ai/command-mode` (edit by voice)
- Second hotkey: SayKey copies the selected text, you speak an instruction, cleanup rewrites it and the result replaces the selection.

## v3

### P7 · `perf/streaming` (streaming transcription)
- Deepgram streaming so text is ready at release. Only if daily use after P1 to P3 shows latency is the main pain point; measure first.

## Not planned
Screen-context reading, whisper mode, macOS/mobile, accounts or sync, telemetry.
