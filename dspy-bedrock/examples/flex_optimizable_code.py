"""dspy.Flex: when the module's *procedure* is what needs optimizing, not its wording.

WHAT FLEX IS
------------
Every other DSPy module has a fixed shape. `dspy.Predict` is always one LM call;
`dspy.ChainOfThought` is always one LM call with a reasoning field. An optimizer like
`dspy.MIPROv2` can rewrite the instructions and pick better demos, but it cannot change
the shape: one call in, one call out.

`dspy.Flex` makes the shape itself the thing being optimized. Its implementation is a
`dspy.Module` subclass held as *source code*, readable at `flex.module_src`. The baseline
source is trivial - one `dspy.Predict` over your whole signature (or one `dspy.RLM`, if
you pass `tools=`, so the baseline can reach them). `dspy.GEPA` recognises `Flex` by type
and, via its `code_proposer` parameter, rewrites that source: it may split one predictor
into three, insert plain Python between them, add a retry, or replace an LM step with
deterministic code entirely. `named_predictors()` returns `[]` because a Flex has no
prompts to tune - its one update unit is `module_src`.

WHEN TO REACH FOR IT
--------------------
Reach for Flex when you can already feel that the right answer is an *algorithm* and the
LM is being asked to simulate one. Symptoms: the task has sub-steps you could name; it
needs exact arithmetic or format normalisation; the failures are not "the model
misunderstood" but "the model did step 3 before step 2". Those are procedure bugs, and no
amount of prompt tuning fixes a procedure bug reliably.

Do NOT reach for it when one prompt genuinely does the job. Flex executes its source in a
sandboxed interpreter on every forward - never in the host process - so it is heavier than
`dspy.Predict` and needs Deno. If instruction tuning already works, stop there.

THE TASK HERE
-------------
Invoice footers, the shape from the DSPy docs, extended until the procedure matters:
mixed locales (`1.234,56 EUR` vs `$1,234.56`), space thousands separators, credits in
parentheses, and labels that look like the grand total but are not (`Subtotal`,
`Total Tax`, `Total Shipping`). Output is integer cents plus an ISO 4217 code.

A prompt gets `1.234,56 EUR` wrong in a way you cannot reliably reword away - it is a
convention, not a nuance. Five lines of Python get it right every time. So this file
shows both halves:

  1. The Flex baseline source, printed. This is GEPA's starting point and costs nothing.
  2. `parse_amount_cents` / `detect_currency` / `grand_total_line` below - hand-written,
     deterministic, run against the hard cases with no LM at all. This is roughly the
     code a `code_proposer` run would converge on: let the LM find *which line* is the
     grand total, then let Python parse the number.
  3. The Flex baseline actually running, for comparison, if Deno and `.env` are present.

Optimization itself is not here. `dspy.GEPA` lives in `examples/gepa_async.py`.

COST
----
Steps 1 and 2 cost nothing - no LM, no Deno, no AWS. Step 3 is three small Bedrock calls,
one per footer, each a few hundred tokens.

PREREQUISITES
-------------
Steps 1 and 2 need nothing. Step 3 needs a `.env` (see `.env.example`) and Deno.
"""

import shutil
import subprocess
import sys

import dspy

from dspy_bedrock.config import ConfigError, load
from dspy_bedrock.lm import configure
from dspy_bedrock.scenarios import (
    FOOTERS,
    InvoiceTotal,
    detect_currency,
    grand_total_line,
    parse_amount_cents,
)

# Symbol or ISO code -> ISO 4217 code. Codes first, so an explicit "CAD" beats a "$".

# Labels that contain a grand-total word but are not the grand total.


def deno_version() -> str | None:
    """Version string of the Deno that `dspy.PythonInterpreter` would use, or None.

    Resolution order mirrors DSPy's own: the binary managed by `pip install "dspy[deno]"`
    first, then PATH. Checked up front because Flex runs its source in the interpreter on
    every forward - even the one-Predict baseline - so without Deno the first call raises
    `CodeInterpreterError` from inside the module, after the LM is already configured.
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
Steps 1 and 2 above needed nothing. Step 3 needs Deno: dspy.Flex executes its
module_src inside dspy.PythonInterpreter (Deno + Pyodide + WASM), never in this
process, so optimizer-authored code cannot touch your filesystem, network or
credentials. That isolation is the point, and it is not optional.

Install one of:
  uv add 'dspy[deno]'                          # a Deno managed by the Python package
  curl -fsSL https://deno.land/install.sh | sh # upstream installer, read it first
  <your package manager> install deno          # e.g. dnf install deno

Then re-run this script.

There is also dspy.LocalInterpreter, which needs no Deno - but it runs generated code
in a plain subprocess with your full user authority: your files, your AWS credentials,
your network. It is not a sandbox. This example does not offer it as an option on
purpose; if you want it, make that choice deliberately."""


def main() -> None:
    # tools= is left off deliberately: passing it switches the Flex baseline from one
    # dspy.Predict to one dspy.RLM, which is a different lesson. max_predictor_calls is
    # the circuit breaker on optimizer-authored code - the baseline makes exactly one LM
    # call, but a decomposed version GEPA writes might make one per invoice line, and
    # this is what stops a proposed loop from billing per line forever.
    flex = dspy.Flex(InvoiceTotal, max_predictor_calls=8)

    print("-- 1. the baseline dspy.Flex source -----------------------------------")
    print("this is what GEPA's code_proposer would rewrite:\n")
    print(flex.module_src)
    print(f"\nnamed_predictors(): {flex.named_predictors()}  <- nothing to prompt-tune")

    print("\n-- 2. the procedure, in deterministic Python (no LM, no spend) --------")

    for footer in FOOTERS:
        line = grand_total_line(footer)
        print(
            f"{line.strip():<40} -> {parse_amount_cents(line):>8} {detect_currency(line)}"
        )

    print("\nevery one of those is exact, and no prompt wording can make the European")
    print("convention parse correctly as reliably as the digit-counting rule does.")

    if deno_version() is None:
        sys.exit(DENO_MISSING)

    try:
        settings = load()
    except ConfigError as error:
        sys.exit(str(error))

    configure(settings)

    print("\n-- 3. the dspy.Flex baseline, running --------------------------------")

    for footer in FOOTERS:
        result = flex(footer=footer)
        expected = grand_total_line(footer)
        print(
            f"flex: {result.total_cents:>8} {result.currency}   "
            f"python: {parse_amount_cents(expected):>8} {detect_currency(expected)}"
        )


if __name__ == "__main__":
    main()
