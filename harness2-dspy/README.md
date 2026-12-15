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
```

A run writes `library/accounting.json` (gitignored). Each task appends an entry; delete
it to start the domain over. One run is about 40 LM calls per task, 120 for the three
toy ledgers - a few dollars on Sonnet. Upstream Harness2 spends roughly 4,000 agent
runs per task; for scale, `dspy.GEPA(auto="light")` on a comparable two-predictor
program is 754 metric calls.

## What running it found

**Base is already right.** Measured live on Sonnet 4.6, all three ledgers: base
correct, delivered correct, in 85 seconds. Sonnet deduplicates 23 rows in its head, so
these tasks cannot show the loop helping. Measuring that needs a weaker agent model or
ledgers with hundreds of rows - the loop is not the bottleneck, the task set is.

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
