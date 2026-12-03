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

import re
import shutil
import subprocess
import sys

import dspy

from dspy_bedrock.config import ConfigError, load
from dspy_bedrock.lm import configure

# Symbol or ISO code -> ISO 4217 code. Codes first, so an explicit "CAD" beats a "$".
CURRENCIES = {
    "USD": "USD",
    "EUR": "EUR",
    "GBP": "GBP",
    "JPY": "JPY",
    "CHF": "CHF",
    "CAD": "CAD",
    "€": "EUR",
    "$": "USD",
    "£": "GBP",
    "¥": "JPY",
}

# Labels that contain a grand-total word but are not the grand total.
NOT_THE_TOTAL = ("sub", "tax", "ship", "discount", "deposit", "paid")
IS_THE_TOTAL = ("total", "due", "payable", "balance")

FOOTERS = (
    """\
Subtotal:        1.100,00 EUR
Total Tax:         134,56 EUR
Total Shipping:      0,00 EUR
Gesamtbetrag / Total Due: 1.234,56 EUR""",
    """\
Subtotal                $1,180.00
Total Shipping             $54.56
Amount Payable          $1,234.56""",
    """\
Items                USD 1 234.56
Credit note applied      (300.00)
Balance Due            USD 934.56""",
)


def detect_currency(text: str) -> str:
    """ISO 4217 code for one amount, from a symbol or a bare code; 'XXX' when unknown.

    shortcut: an allowlist, not "any three capitals" - the regex version reports "DUE"
    as the currency of `TOTAL DUE: 100 EUR`. Extend CURRENCIES, or move to
    `babel.numbers`, when more currencies show up.
    """
    for token, code in CURRENCIES.items():
        if token in text:
            return code

    return "XXX"


def parse_amount_cents(text: str) -> int:
    """Signed integer cents from one amount, in either the US or the European convention.

    The rule that makes `1.234,56` and `1,234.56` both work: look at the last `,` or `.`
    and count the digits after it. One or two digits means it is the decimal separator;
    anything else means it is a thousands separator and there is no fractional part.

    Cents are integers end to end. A float would make `0.1 + 0.2` a rounding bug in
    someone's invoice.

    shortcut: covers `,` / `.` / space separators and parentheses for credits, and
    nothing else - in particular `1.234` is read as 1234.00, which is genuinely
    ambiguous. Swap in `babel.numbers.parse_decimal` with a real locale the moment
    locales arrive as data rather than as guesses.
    """
    negative = "(" in text or text.strip().startswith("-")
    digits = re.sub(r"[^\d.,]", "", text)

    if not digits.strip(".,"):
        raise ValueError(f"no amount in {text!r}")

    whole, fraction = digits, ""
    separator = max(digits.rfind(","), digits.rfind("."))

    if separator != -1 and len(digits) - separator - 1 in (1, 2):
        whole, fraction = digits[:separator], digits[separator + 1 :]

    cents = int(re.sub(r"\D", "", whole) or 0) * 100 + int(fraction.ljust(2, "0"))

    return -cents if negative else cents


def grand_total_line(footer: str) -> str:
    """The line holding the amount the customer owes.

    Last match wins: invoices build up to the total, and a later `Total Due` overrides an
    earlier `Total`. Lines are rejected on a disqualifying word before they are accepted
    on a qualifying one, so `Total Tax` never counts.
    """
    candidates = []

    for line in footer.splitlines():
        # the label is whatever precedes a colon or a run of two or more spaces, so a
        # trailing "(incl. tax)" on a total line cannot disqualify it
        label = re.split(r":|\s{2,}", line, maxsplit=1)[0].lower()

        if any(word in label for word in NOT_THE_TOTAL):
            continue

        if any(word in label for word in IS_THE_TOTAL):
            candidates.append(line)

    if not candidates:
        raise ValueError(f"no grand total line in {footer!r}")

    return candidates[-1]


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


class InvoiceTotal(dspy.Signature):
    """Read an invoice footer and report the grand total the customer owes.

    Ignore subtotals, tax lines and shipping lines. Amounts may be written in either the
    US convention (1,234.56) or the European one (1.234,56). A credit is negative.
    """

    footer: str = dspy.InputField(desc="raw invoice footer, any locale, any layout")
    total_cents: int = dspy.OutputField(desc="grand total in minor units, e.g. 123456")
    currency: str = dspy.OutputField(desc="ISO 4217 code, e.g. EUR")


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
