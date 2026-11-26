# Direction

This is the fixed point every session steers by. Changing anything here needs Yasen's explicit OK and an entry in [`DECISIONS.md`](DECISIONS.md). Last changed: D-003 (2026-11-26).

## Purpose
Hold a key, talk, and clean text appears where your cursor is, in any Windows app. SayKey is an open-source (MIT) alternative to Wispr Flow: a small Windows tray app. Details: [`README.md`](../README.md).

## Who it is for
Yasen, every day. Others are welcome later, but there is no public launch: the GitHub repo stays private until Yasen says otherwise.

## Principles
1. **Audio is private.** Audio stays in memory only, is never logged and never written to disk. Keys never go in the repo.
2. **Near-zero idle use.** About 0% CPU and minimal RAM while waiting for the hotkey.
3. **Offline fallback always works.** If Deepgram is unreachable, local Whisper transcribes.
4. **Free to run.** No paid dependency required.
5. **Your clipboard is yours.** Anything SayKey puts on the clipboard to insert text is restored afterwards.
6. **Every cloud step is optional and degrades.** Deepgram falls back to Whisper; AI cleanup falls back to the raw transcript.
7. **No screen reading.** The only app context SayKey uses is the foreground app's name (for per-app tone).

The hotkey is allowed to change: Ctrl+Alt+O is the default, not a fixed rule.

## What it is not
A paid tool, a cloud-only tool, a background service that keeps working while idle, or anything that reads the screen or sends telemetry.

## Goals
Current goal: **v1 daily driver** (ROADMAP P1 to P4, tagged v2.0.0), without breaking the principles above.
