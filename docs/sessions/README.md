# Session logs

Write one file per session, named `YYYY-MM-DD-<topic>.md`. Keep it under about 40 lines, because it is only read when STATE points to it.

```markdown
# YYYY-MM-DD: <topic>
**Branch:** <branch> · **Workstream:** <area>

## Goal
What Yasen asked for, in one or two lines.

## Done
- What changed (files, systems), with commit hashes.

## Why
- The reasoning a future session needs, including what was tried and rejected.

## Verified
- What was actually tested, and what was **not**.

## Follow-ups
- Moved into STATE's backlog or open questions.

## System friction
- Where the session system itself got in the way (stale STATE, unclear rule, missing step, wasted reads), one or two lines. Or "none".
```
