# shared/state_copy/

Gives one task a consistent copy of another task's state, on one core or two,
with no lock. The first user is gen-inhibit's status page, which copies the
CAN worker's state.

There is no code yet. The spec was approved on 2026-12-29.

| File | What | Owner |
|---|---|---|
| `SPEC.md`, `VALIDATION.md` | the component's spec, S1 to S10, and why each requirement is written as it is | the reviewers: a change is drafted by the reviewer of the project that needs it, and ruled by the user in that reviewer's session |

The code and its unit tests will be product code, owned by the implementor of
the project that needs the change. `VERIFICATION.md` and the checks that it
rests on will be that project's tester's.
