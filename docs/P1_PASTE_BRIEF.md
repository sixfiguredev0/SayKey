# P1 brief: `output/paste` (type into the focused app)

Scoped 2026-11-26. Not started in code. Read with [`ROADMAP.md`](ROADMAP.md) P1 and [`DIRECTION.md`](DIRECTION.md) principles 1, 2, 5.

## Outcome
Ctrl+Alt+O, talk, Ctrl+Alt+O: the transcript is pasted at the cursor of the window that had focus when recording started. Focus never leaves that window. The clipboard holds what it held before.

## What exists to reuse (`saykey/ui.py`)
- `foreground_window()`, `activate_window()`, and `Popup.previous_window` (set in `SayKey.show`) already remember the target window.
- `Popup.fade_preview` already shows that a non-activating window (`Qt.WindowDoesNotAcceptFocus`, `WA_ShowWithoutActivating`) works in this app.
- `finish()` is the single place a transcript arrives, after cleanup or fallback.

## Changes
1. **Setting** `review_before_insert` (bool, default `False`) in `config.DEFAULTS`, the Settings General page and the tray menu. `True` = today's behaviour (focused, editable popup). `auto_copy` stays as it is for review mode.
2. **Don't steal focus when not reviewing.** In `show()`, skip `activateWindow`/`activate_window`/`setFocus` and show the popup without activating it, so it is a status indicator (timer, waveform, sweep) only. Hotkey stop already works without focus. Mic-button click must not take focus either.
3. **Insert** (new small function, in `winapi.py` next to the other Win32 code):
   - snapshot every clipboard format Qt exposes (`QMimeData.formats()` and `data()`);
   - set the transcript, marked with `ExcludeClipboardContentFromMonitorProcessing` so it stays out of Win+V history and cloud clipboard;
   - if the foreground window isn't the target, `SetForegroundWindow(target)`;
   - `SendInput` Ctrl+V (key-up for any modifier still held first);
   - after about 150 ms, restore the snapshot (a QTimer, not a sleep on the UI thread).
4. **Fallbacks:** no target window, target gone, or `SendInput` returns 0 (for example an elevated window, which Windows blocks) → leave the text on the clipboard and show the generic "Transcript copied" tray message. Never put transcript text in the notification (QA finding 09).
5. **Hide the popup** right after insert, no fade wait (QA finding 03 was focus during the fade).

## Out of scope (later phases)
Hold-to-talk and hotkey choice (P2). Esc-to-discard while not focused (P2 can add a temporary Esc hotkey while recording). Typing character by character instead of pasting. Per-app paste quirks beyond the test list.

## Tests
- Unit: insert sequence with mocked clipboard and `SendInput`: snapshot, set, paste, restore order; fallback on `SendInput` = 0; history-exclusion format present.
- Existing 46 tests still pass.
- Manual on the real desktop: Notepad, Chrome textarea, VS Code, one chat app (Discord or Slack), Windows Terminal. Check: text at cursor, old clipboard back (text and an image), focus stays in target, idle CPU about 0% in Task Manager.

## Risks
- Ctrl+V isn't paste everywhere (some terminals, games). Fallback is the clipboard.
- Some apps read the clipboard lazily; 150 ms may be too short. Make it one constant, tune it in manual testing.
- Delayed-render clipboard formats (Office) may not snapshot fully. Text, HTML and images are the minimum to restore.
