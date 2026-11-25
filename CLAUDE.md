## Session protocol (session-os)

Work happens in **one session per workstream**. These files carry the memory between sessions:

| File | Read when | Updated |
|---|---|---|
| `CLAUDE.md` (this file) | always (auto-loaded) | rarely, only with Yasen's OK |
| `docs/STATE.md` | **at the start of every session** | at the end of every session (rewrite) |
| `docs/DIRECTION.md` | before product, design or scope work | only with Yasen's OK |
| `docs/DECISIONS.md` | when a task touches an earlier choice | append when a decision is made |
| `docs/ROADMAP.md` | when choosing the next workstream | when a phase is done or the order changes |
| `docs/sessions/*.md` | only when STATE links one that matters for the task | one new file per session |

**Start.**
1. Read `docs/STATE.md`.
2. From the task, decide which other files are relevant, and read only those. Do not read session logs or old docs "just in case".
3. Reply in at most 5 lines: what you understood, which workstream this is, the plan, and anything that conflicts with DIRECTION or DECISIONS.
4. Only then start working.

**During.**
- One workstream per session, on a branch `<area>/<topic>`.
- Don't fix unrelated things on the way. Note them for STATE's backlog instead.
- If the task would change DIRECTION or an active DECISION, **stop and ask Yasen**. If he agrees, record a new decision. If he doesn't, don't do it.
- Verify before calling anything done: run it, test it, look at it. Say plainly what you could not verify.

**End:** Yasen types `/wrap` (the session-os skill). Parallel sessions wrap one at a time, never at once.
