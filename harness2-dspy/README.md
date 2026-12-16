# harness2-dspy

Harness2-style **label-free** refinement around a DSPy 3.5 `ReAct` agent. The model's
weights never change; the loop edits the *harness* around it - instructions plus tools
chosen from a vetted menu - one Propose, Probe, Compose, Select, Reflect step per task:

1. Run the base harness and keep its trajectories.
2. Two improvers propose edits: **INV** changes procedure and tool use, **DOM** adds
   what a practitioner would check.
3. Run each candidate once on the same task.
4. A composer keeps only edits a specific trajectory step shows helped. Keeping the
   base is a valid outcome.
5. A blind selector picks the answer to deliver, with labels shuffled and harnesses
   hidden.
6. A reflector writes at most one lesson to a per-domain library later tasks read.

No gold answers, rubric or score reach any improver or the selector. Gold is used only
for the final printout. The improver never writes code that gets executed: tools are
enabled from a fixed menu, and an invalid proposal inherits the current harness.

The improver prompts are condensed from
[google-research/harness2](https://github.com/google-research/harness2) (Apache-2.0).

## Run it

```sh
uv sync
uv run pytest --cov                      # offline: DummyLM answers every call

# live: AWS_PROFILE and AWS_REGION in the environment, any LiteLLM model string
uv run harness2-dspy --lm bedrock/us.anthropic.claude-sonnet-4-6
uv run harness2-dspy --lm <agent model> --improver-lm <stronger model> --k 2

# the experiment below: a weak agent, big ledgers, optionally a narrower tool menu
uv run harness2-dspy --lm bedrock/us.anthropic.claude-haiku-4-5-20251001-v1:0 \
  --improver-lm bedrock/us.anthropic.claude-sonnet-4-6 --tasks 6 --rows 300 \
  [--menu read_ledger,count_duplicates]
```

A run writes `library/accounting.json` (gitignored). Each task appends an entry; delete
it to start the domain over. One run is about 40 LM calls per task, 120 for the three
toy ledgers - a few dollars on Sonnet. Upstream Harness2 spends roughly 4,000 agent
runs per task; for scale, `dspy.GEPA(auto="light")` on a comparable two-predictor
program is 754 metric calls.

## Does the loop help? Only when the menu can close the gap

On the toy ledgers the base agent is already right, so there is nothing to improve.
Headroom first, measured with the base harness alone: Haiku 4.5 gets **6/6** on 18-row
ledgers and **0/6** on 300-row ones (375 rows with the repeats). It sums by eye and
lands far off - 35,451 where the answer is 87,714.

Then the loop on those six 300-row ledgers, Haiku as the agent and Sonnet 4.6 as the
improver, one pass each:

| tool menu | base | delivered | time |
|---|---|---|---|
| full: `read_ledger`, `sum_amounts`, `count_duplicates` | 0/6 | **6/6** | 220s |
| no `sum_amounts`: `read_ledger`, `count_duplicates` | 0/6 | **0/6** | 779s |

The 6/6 is real but easy. Every adopted harness turns on
`sum_amounts(dedupe_by_txn_id=True)`, a tool that answers the question in one call, so
what the loop learned was which tool to use. It did learn that within a single task:
ledger-1 was fixed before the library held any lesson.

The ablation is the honest test, and it shows the limit. With the arithmetic tool gone,
the improvers wrote the right procedure - read, find duplicates, keep one row each,
filter by sign, sum - and Haiku still could not carry it out by hand over 375 rows.
Some answers moved closer (33,571 to 53,588 against 104,201), one moved further away
(81,915 to 63,648), none came out right. The blind selector had the source ledger and
still could not tell a right answer from a wrong one, because checking it is the same
arithmetic.

So editing instructions does not close a capability gap. The loop helped exactly when
the vetted menu contained something that closed it, which makes the tool menu, not the
prompt editing, the part worth designing. This is one pass over six tasks with no
repeats: indicative, not a measurement with error bars.

An adopted harness once named the dedupe parameter `dedupe=true` rather than
`dedupe_by_txn_id=true`, and Haiku called the tool correctly anyway.

### The library kept one lesson six times

On that full-menu run the reflector wrote the same lesson for all six tasks in
different words, so the library grew without learning anything. It now sees the
lessons already stored and is told a rephrasing is not a new lesson; `main()` also
drops a verbatim repeat. Rerun on the same six ledgers:

| | lessons stored | distinct | delivered |
|---|---|---|---|
| before | 6 | 1 | 6/6 |
| after | 3 | 3 | 6/6 |

The three that survive say different things - use the dedupe flag, use the
aggregation tool rather than summing raw rows, pass `sign` rather than filtering by
hand - and the last three tasks added nothing. One caveat: the second lesson justifies
itself with "the raw output may be truncated", which is not true here: `read_ledger`
returns the whole ledger. The reflector reports causes the trajectories do not show,
so a lesson is a hypothesis to re-check, which is how the proposer is told to read
them.

## What running it found

**Base is already right on the toy ledgers.** Measured live on Sonnet 4.6, all three:
base correct, delivered correct, in 85 seconds. Sonnet deduplicates 23 rows in its
head, which is why the experiment above uses Haiku and 300-row ledgers.

**Bedrock Claude rejects `temperature=0.7`.** "`temperature` may only be set to 1 when
thinking is enabled." The agent LM sends no temperature at all; the improver sends 1.0.

**A broad `except` hid that.** Every rollout became `answer=None`, the selection pool
came out empty, and `pool[0]` raised an `IndexError` that said nothing about Bedrock.
An all-failed step now raises with the first failure's trajectory.

**The composer overfit to task 1.** Carrying each task's adopted harness forward as
the next base meant "get the correct *net* total" reached the refunds and charges
questions. Each task now starts from `BASE`, as Harness2 does, and earlier entries
reach the proposer only as examples to re-check. On the live run each adopted harness
is worded for its own question.

**One ledger gave no signal.** All five duplicated rows in the refunds ledger were
charges, so summing refunds *without* deduplicating was also correct - the task could
not tell a careful agent from a careless one. Duplicates are now drawn from both signs,
and a test asserts the naive sum is wrong on every ledger.

The reflector sometimes writes a sentence explaining why it has no lesson rather than
the empty string it is asked for; the library keeps it, which is noise, not harm.

## Layout

```
src/harness2_dspy/loop.py   tasks, tool menu, agent, improver signatures, the loop, CLI
tests/test_loop.py          the loop driven by DummyLM, and the task-set invariants
```
