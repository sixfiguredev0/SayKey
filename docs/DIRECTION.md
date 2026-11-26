# Direction

This is the fixed point every session steers by. Changing anything here needs Yasen's explicit OK and an entry in [`DECISIONS.md`](DECISIONS.md).

## Purpose
Press a key, talk, paste. SayKey is a tiny Windows tray app that turns speech into clipboard text in about a second and a half. Details: [`README.md`](../README.md).

## Who it is for
Yasen first. Wider users `{{to confirm}}`.

## Principles
1. **Audio is private.** Audio stays in memory only, is never logged and never written to disk. Keys never go in the repo.
2. **Near-zero idle use.** About 0% CPU and minimal RAM while waiting for the hotkey.
3. **Offline fallback always works.** If Deepgram is unreachable, local Whisper transcribes.
4. **Free to run.** No paid dependency required.

The hotkey is allowed to change: Ctrl+Alt+O is the default, not a fixed rule.

## What it is not
A paid tool, a cloud-only tool, or a background service that keeps working while idle.

## Goals
Core v1 is done. Current goal: polish and a settings menu, without breaking the principles above.
