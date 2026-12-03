"""dspy.RLM: when the context is too big, too messy, or too unevenly relevant to prompt.

WHAT RLM IS
-----------
A normal `dspy.Predict` puts your whole context into the prompt and hopes the model
reads all of it. RLM does something different: it starts a Python REPL, binds your
inputs there as *variables*, and lets the model write code against them. The model
sees a few hundred characters of schema, not a few hundred kilobytes of data. It
explores with `print()`, computes with Python, and when a step needs judgement rather
than arithmetic it calls `llm_query(prompt)` on a narrowed slice. Then `SUBMIT(...)`.

WHEN TO REACH FOR IT
--------------------
Reach for RLM when the answer depends on *all* of a large input but only a sliver of it
is interesting, or when it needs exact arithmetic. That is "context rot": accuracy falls
as the prompt grows, because the relevant tokens are diluted by irrelevant ones. Three
signals that you want RLM:

  1. The answer is a computation (median, sum, join, diff, top-k) - an LLM reading a
     prompt approximates these; Python does not.
  2. The answer is a needle, and quoting it exactly matters - the model re-reads the
     variable instead of retyping from memory.
  3. The input is bigger than you want to pay for on every call.

Do NOT reach for it when the context fits comfortably in a prompt and the task is pure
judgement. RLM costs you one main-LM call per REPL iteration on top of the sub-LM calls,
so for a small input it is strictly more expensive than `dspy.Predict`.

THE TASK HERE
-------------
1,200 synthetic support-ticket records. One question with three parts, each chosen to
break a different leg of the prompt-stuffing approach:

  - which region has the worst *median* close time for P1 tickets  -> exact arithmetic
  - how many minutes that median is                                -> a number, not a vibe
  - what those slow P1 tickets have in common                      -> judgement, but over
                                                                      ~80 rows, not 1,200

The script computes the true answer in Python first and prints it, so you can score the
run instead of trusting it. Then it runs RLM, and then it runs a plain `dspy.Predict`
over the identical records so you can see the contrast on the same input.

COST
----
Two Bedrock conversations per run. RLM: up to 8 main-LM calls (short prompts) plus up to
6 sub-LM calls (one narrowed slice each). Predict: ONE call carrying all 1,200 records -
about 150k characters, roughly 37k input tokens. That single call dominates the bill and
exists only to make the point; lower RECORD_COUNT, or delete it, to spend less.

PREREQUISITES
-------------
A `.env` (see `.env.example`) and Deno, which `dspy.PythonInterpreter` runs the REPL in.
Neither is installed by this script; it exits with instructions if either is missing.
"""

import random
import shutil
import statistics
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass

import dspy

from dspy_bedrock.config import ConfigError, load
from dspy_bedrock.lm import bedrock_lm, configure

# Big enough that stuffing it into a prompt is visibly a bad idea, small enough that the
# one contrast Predict call stays cheap. This is the only knob that moves the bill.
RECORD_COUNT = 1200

REGIONS = ("us-east-1", "us-west-2", "eu-west-1", "ap-south-1")
SEVERITIES = ("P1", "P2", "P3", "P4")
CAUSES = (
    "disk pressure on a single host",
    "a slow downstream dependency",
    "a bad config push, rolled back",
    "a noisy alarm with no customer impact",
    "connection pool exhaustion under retry storm",
)

# The planted signal: P1s in one region are far slower and mostly share one root cause.
# Deterministic, so ground_truth() below is the real answer, not a guess.
SLOW_REGION = "eu-west-1"
SLOW_CAUSE = "an expired TLS certificate after an unattended rotation"

QUESTION = (
    "Across P1 tickets only, which region has the highest median minutes_to_close? "
    "Report that region, its median in minutes, and in one sentence what its slow P1 "
    "tickets have in common."
)


@dataclass(frozen=True)
class Ticket:
    ticket_id: str
    day: str
    region: str
    severity: str
    minutes_to_close: int
    summary: str


def build_tickets(count: int = RECORD_COUNT, seed: int = 7) -> list[Ticket]:
    """The corpus. Seeded, so every run and every test sees the same records."""
    rng = random.Random(seed)  # noqa: S311 - synthetic demo corpus, not security
    tickets = []

    for index in range(count):
        region = rng.choice(REGIONS)
        severity = rng.choice(SEVERITIES)
        planted = region == SLOW_REGION and severity == "P1" and rng.random() < 0.8

        tickets.append(
            Ticket(
                ticket_id=f"TCK-{index:05d}",
                day=f"2026-{rng.randint(1, 9):02d}-{rng.randint(1, 28):02d}",
                region=region,
                severity=severity,
                minutes_to_close=(
                    rng.randint(400, 900) if planted else rng.randint(15, 240)
                ),
                summary=SLOW_CAUSE if planted else rng.choice(CAUSES),
            )
        )

    return tickets


def render(tickets: list[Ticket]) -> str:
    """One record per line. A format a model can parse with two str.split calls."""
    return "\n".join(
        f"{ticket.ticket_id} | {ticket.day} | region={ticket.region} | "
        f"severity={ticket.severity} | minutes_to_close={ticket.minutes_to_close} | "
        f"summary={ticket.summary}"
        for ticket in tickets
    )


def ground_truth(tickets: list[Ticket]) -> dict[str, object]:
    """The answer, computed here so the RLM run can be scored rather than believed."""
    by_region: dict[str, list[int]] = defaultdict(list)

    for ticket in tickets:
        if ticket.severity == "P1":
            by_region[ticket.region].append(ticket.minutes_to_close)

    medians = {
        region: statistics.median(minutes) for region, minutes in by_region.items()
    }
    worst = max(medians, key=medians.__getitem__)
    slowest = max(
        (ticket for ticket in tickets if ticket.severity == "P1"),
        key=lambda ticket: ticket.minutes_to_close,
    )

    return {
        "medians_by_region": medians,
        "slowest_region": worst,
        "median_minutes": medians[worst],
        "slowest_ticket": slowest,
    }


def deno_version() -> str | None:
    """Version string of the Deno that `dspy.PythonInterpreter` would use, or None.

    Resolution order mirrors DSPy's own: the binary managed by `pip install "dspy[deno]"`
    first, then PATH. Checked up front because RLM pays for a main-LM call *before* it
    first touches the interpreter, so a missing Deno would otherwise cost money and then
    raise `CodeInterpreterError` from inside the module.
    """
    try:
        # managed Deno from `uv add 'dspy[deno]'` - not on PATH, so this comes first
        from deno import find_deno_bin

        executable = find_deno_bin()
    except (ImportError, FileNotFoundError):
        executable = shutil.which("deno")

    if executable is None:
        return None

    try:
        # safe: executable comes from shutil.which, args are a fixed literal
        probe = subprocess.run(  # noqa: S603
            [executable, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None

    return (
        probe.stdout.splitlines()[0] if probe.returncode == 0 and probe.stdout else None
    )


DENO_MISSING = """\
Deno is not installed, and dspy.PythonInterpreter runs the RLM REPL inside it
(Deno + Pyodide + WASM, so generated code cannot touch your filesystem, network or
credentials). RLM and Flex cannot run without it.

Install one of:
  uv add 'dspy[deno]'                          # a Deno managed by the Python package
  curl -fsSL https://deno.land/install.sh | sh # upstream installer, read it first
  <your package manager> install deno          # e.g. dnf install deno

Then re-run this script. Nothing else is needed.

There is also dspy.LocalInterpreter, which needs no Deno - but it runs generated code
in a plain subprocess with your full user authority: your files, your AWS credentials,
your network. It is not a sandbox. This example does not offer it as an option on
purpose; if you want it, make that choice deliberately."""


class SupportAudit(dspy.Signature):
    """Answer a question about a set of support tickets.

    The tickets are one record per line: ticket id, day, region=, severity=,
    minutes_to_close=, summary=. Compute numbers exactly rather than estimating them.
    """

    records: str = dspy.InputField(desc="support ticket records, one per line")
    question: str = dspy.InputField()
    slowest_region: str = dspy.OutputField(desc="AWS region name")
    median_minutes: float = dspy.OutputField(desc="median minutes_to_close for its P1s")
    common_theme: str = dspy.OutputField(desc="one sentence")


def main() -> None:
    tickets = build_tickets()
    records = render(tickets)
    truth = ground_truth(tickets)

    print(
        f"{len(tickets)} records, {len(records):,} characters "
        f"(~{len(records) // 4:,} tokens)"
    )
    print(f"\nquestion: {QUESTION}")
    print("\n-- ground truth, computed in Python -------------------------------------")
    print(f"median P1 minutes by region: {truth['medians_by_region']}")
    print(f"worst region:   {truth['slowest_region']}")
    print(f"median minutes: {truth['median_minutes']}")
    print(f"slowest P1:     {truth['slowest_ticket']}")

    if deno_version() is None:
        sys.exit(DENO_MISSING)

    try:
        settings = load()
    except ConfigError as error:
        sys.exit(str(error))

    configure(settings)

    # Budgets. max_iters caps REPL rounds, and each round is one main-LM call: the model
    # needs roughly explore -> aggregate -> narrow -> submit, so 8 leaves slack without
    # letting a confused run bill twenty rounds. max_llm_calls caps sub-LM calls; this
    # task needs one or two slices, so 6 is generous. Both are cost ceilings, not goals.
    #
    # sub_lm points at BEDROCK_SUB_MODEL_ID because the sub-queries are the easy half of
    # the work - read ~80 summaries, name the pattern - while the main LM does the
    # reasoning and writes the code. Paying frontier prices for the easy half is waste.
    rlm = dspy.RLM(
        SupportAudit,
        max_iters=8,
        max_llm_calls=6,
        sub_lm=bedrock_lm(settings, model_id=settings.sub_model_id),
        verbose=True,
    )

    print("\n-- dspy.RLM ------------------------------------------------------------")
    result = rlm(records=records, question=QUESTION)
    print(f"slowest_region: {result.slowest_region}")
    print(f"median_minutes: {result.median_minutes}")
    print(f"common_theme:   {result.common_theme}")

    print("\n-- dspy.Predict on the identical records -------------------------------")
    print("one call, every record in the prompt. Compare its median to the real one.")
    baseline = dspy.Predict(SupportAudit)(records=records, question=QUESTION)
    print(f"slowest_region: {baseline.slowest_region}")
    print(f"median_minutes: {baseline.median_minutes}")
    print(f"common_theme:   {baseline.common_theme}")


if __name__ == "__main__":
    main()
