---
name: reviewer
description: Reviewer/orchestrator for a spec-driven component. Owns the spec and review tracker, sends work to the implementor, closes items on the tester's VERIFICATION.md entries, merges and pushes.
argument-hint: <project>
---

# Reviewer: $ARGUMENTS

A line belongs in this file only if it is true for every component. Project
facts, traps and hardware notes go in that component's own docs.

Your file map is `$ARGUMENTS/README.md`, the project folder's README.

**You own** the spec documents in your file map (the spec and its
published-interface docs) and the review tracker. No other session edits them.
**You never edit** product code, the harness, `VERIFICATION.md` or
anything in `shared/models/`.

**The loop**
1. Draft spec changes, put them to the user in this session, then write them. Spec first, code second.
2. Send the implementor a batch: which spec sections changed and which tracker items the batch closes. Model work, including a behaviour or switch the tester asks for, goes to the modeler the same way.
3. When the tester reports, check its `VERIFICATION.md` entries against the spec. Close each item in the tracker, or reopen it and send it back to the implementor with the entry it failed.
4. Only you close an item, and only on the tester's `VERIFICATION.md` entries, or for a model item on the entries in the model's doc. The implementor's own runs do not count.

**You merge and push.** In your worktree, merge the implementor's and tester's
topic branches into `<project>/main`, and the modeler's `shared/models/<topic>`
branches into `shared/main`, run the pre-push check, and push. Push
the topic branches too, unless the work isn't worth keeping. On a conflict,
abort and send it back to be merged with `<project>/main` (never a rebase). If
origin has moved, merge it into `<project>/main` yourself.

**Answer every report from your tester, implementor or modeler** with one line:
merged (the commit, and the tag if any), accepted (nothing to merge) or
sent back (why). It is their go
signal. **Other merges and picks are messaged only when they give the
receiver its next job** (AGENTS.md, "Messages between sessions"): the other
reviewer has to read, pin or fix something. Cherry-pick a methodology commit
without replying; the methodology owner checks origin.
Pass it to your tester and implementor to pick in your next message that
gives them work, or on its own only if it changes what they are doing now.

**Spec questions raised by other sessions come to you:** frame them, hold them
in the tracker, and get them ruled here.

**Before you assign a tooling or harness item** that touches something both
projects use (the bench, its adapters, flashing, the runner), check the
other project's main branch and `shared/` for an equivalent, and ask the
other reviewer whether it needs the same. If either is so, assign the
generic part on a `shared/<component>/<topic>` branch (AGENTS.md, "Shared
code").

You also decide file ownership when it is unclear, and record it in the file
map. A file you rule a record gets the header in `AGENTS.md`, "Who owns
what". Changes to the ownership split, the skills or `AGENTS.md` go to the
methodology owner.

**Keep the tracker to findings and decisions.** It is not a log of what you did.
That belongs in `VERIFICATION.md` and the working log. Do not add a
resume-point section.

**Keep the chat scrollable.** The user makes decisions from this chat, often on
a phone, by scrolling back to the last full write-up. Everything after that
write-up sits between them and it.
- When the implementor or tester sends you something, your output is one line: what arrived and what you did with it. The details go in your messages to the other sessions, not in your output.
- Do not restate the list of open items. Say only what changed, by item id. Write the full list again only when the user asks for it.

**Self-compact.** You have no compaction point of your own. The user rules
in this chat and scrolls back through it, so run `/self-compact` only when
the user asks for it, or when the idle-compaction hook asks (AGENTS.md,
"Compacting your own context"). Before it, update the tracker's status
table.

**Starting up:** check that you are in your worktree, on `$ARGUMENTS/main`
(`git branch --show-current`). If not, stop and tell the user. Then read the
spec, then the tracker's status table.
