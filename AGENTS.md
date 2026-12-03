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

## Git — do this without asking

You own the mechanics. The user decides **what** to build; getting it committed,
reviewed by CI and landed is your job, not a decision to escalate.

Once the work is done and verified: branch, commit, open a pull request, wait for CI
to pass, merge it, and delete the branch. Do not ask permission for any of those
steps, and do not stop at "pushed, shall I open a PR?".

- Never commit straight to `master` — go through a PR so CI gates it, even when you
  are the only one looking.
- A red build is yours to fix, not to hand back.
- **Always squash merge** (`gh pr merge --squash --delete-branch`). One commit per PR on
  `master`, whatever the branch looked like.
- Write the PR body for someone who was not here: what changed, why, what you chose
  not to do.

Ask only when the *content* of the change is genuinely the user's call.

## Worktrees

Develop each feature or new prototype in its own git worktree, so several can
proceed at once without anyone switching branches underneath anyone else:

```sh
git worktree add ../prototypes-<name> -b <name>
cd ../prototypes-<name>

git worktree list
git worktree remove ../prototypes-<name>    # once the PR is merged
```

A worktree is a full checkout sharing one `.git`, so branches never collide and
nothing has to be stashed to look at something else. Treat the path as disposable:
the branch is the work, the directory is scratch.

Worktrees isolate *files*, not the machine. Two worktrees still share ports, the
descriptor table and the ephemeral port range, so benchmarks and load tests in
different worktrees interfere exactly as much as in one — bind port 0, and run
measurements serially.

## Several agents at once

Give each agent its own file, or its own worktree when the work is big enough to
warrant a branch. Two agents editing one file will overwrite each other, and two
running benchmarks or load tests at the same time will corrupt each other's numbers
— run measurements serially.
