# Working in this repo

Each top-level directory is an independent project with its own toolchain and
dependencies. There is no root build — `cd` into the project first, and read its
`README.md` before changing anything: commands, conventions, gotchas and known
issues live there, not here. See [README.md](README.md) for the list.

## Comments

Comments are a liability: every one is something a future edit has to keep true, and
a stale comment is worse than none. Write only what the code cannot show.

- **Do** record a non-obvious constraint, a deadlock or lock-ordering hazard, why an
  order matters, or a deliberate shortcut as `shortcut: <limit>, <when to upgrade>`.
- **Don't** restate what the next line does, narrate mechanics, or comment a name
  that already says it (`// DefaultTimeout is the default timeout`).
- Prefer one line. If explaining needs a paragraph, the code probably wants
  restructuring instead.

Same rule for documentation: add a line when it saves the next agent real time, not
to be thorough.

## Finishing a change

Leave the project's formatter, linter and tests clean, and keep its stated coverage
bar met in the same change that moves it. Don't add a test-only injection seam to
reach a branch the project lists as deliberately uncovered.

If you find a bug outside the scope you were given, report it rather than widening
the change.

## Several agents at once

Give each agent its own file. Two agents editing one file will overwrite each other,
and two running benchmarks or load tests at the same time will corrupt each other's
numbers — run measurements serially.
