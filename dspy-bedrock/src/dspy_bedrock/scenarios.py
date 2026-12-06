"""The two scenarios RLM and Flex are demonstrated on, and nothing about either.

Both the example scripts and the console routes need this corpus, these parsing rules
and these signatures. Keeping one copy means the demo and the script cannot drift into
answering slightly different questions - which would make the console's "RLM got the
exact median" claim unverifiable against the example that is supposed to prove it.

The ticket corpus is seeded and the invoice footers are literals, so ``ground_truth``
is the real answer rather than another guess to be compared against.
"""

import random
import re
import statistics
from collections import defaultdict
from dataclasses import dataclass

import dspy

# ------------------------------------------------ RLM: 1,200 support tickets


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


@dataclass(frozen=True)
class Truth:
    """The real answer, so an RLM run can be scored rather than believed."""

    medians_by_region: dict[str, float]
    slowest_region: str
    median_minutes: float
    slowest_ticket: Ticket


def ground_truth(tickets: list[Ticket]) -> Truth:
    """Computed here, not asked of a model: the corpus plants the signal."""
    by_region: dict[str, list[int]] = defaultdict(list)

    for ticket in tickets:
        if ticket.severity == "P1":
            by_region[ticket.region].append(ticket.minutes_to_close)

    medians = {
        region: float(statistics.median(minutes)) for region, minutes in by_region.items()
    }
    worst = max(medians, key=medians.__getitem__)

    return Truth(
        medians_by_region=medians,
        slowest_region=worst,
        median_minutes=medians[worst],
        slowest_ticket=max(
            (ticket for ticket in tickets if ticket.severity == "P1"),
            key=lambda ticket: ticket.minutes_to_close,
        ),
    )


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


# ------------------------------------------- Flex: invoice footers, any locale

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


class InvoiceTotal(dspy.Signature):
    """Read an invoice footer and report the grand total the customer owes.

    Ignore subtotals, tax lines and shipping lines. Amounts may be written in either the
    US convention (1,234.56) or the European one (1.234,56). A credit is negative.
    """

    footer: str = dspy.InputField(desc="raw invoice footer, any locale, any layout")
    total_cents: int = dspy.OutputField(desc="grand total in minor units, e.g. 123456")
    currency: str = dspy.OutputField(desc="ISO 4217 code, e.g. EUR")


# ------------------------------------------------------------------ the training task
# Shared by examples/gepa_async.py and the /train route, so the thing being optimized
# in the console is the same program the example documents.

LEVELS = ("low", "medium", "high")
PRIORITY_FOR = {"low": 3, "medium": 2, "high": 1}
RUBRIC = (
    "The rule is: high means customers cannot complete something right now; "
    "medium means degraded, delayed or staff-only; low means cosmetic."
)


class Triage(dspy.Signature):
    """Assign a severity to an incident note."""

    note: str = dspy.InputField()
    severity: str = dspy.OutputField(desc="one of: low, medium, high")


class Rank(dspy.Signature):
    """Turn a severity into an on-call priority number."""

    note: str = dspy.InputField()
    severity: str = dspy.InputField()
    priority: int = dspy.OutputField(desc="1 is most urgent, 3 is least")


def triage_metric(gold, pred, trace=None, pred_name=None, pred_trace=None):
    """Half the score for severity, half for a consistent priority, and feedback that
    names the gold label and restates the rubric so reflection has something to use."""
    severity = str(getattr(pred, "severity", "") or "").strip().lower()
    priority = getattr(pred, "priority", None)
    score = 0.0
    notes = []

    if severity not in LEVELS:
        notes.append(
            f"Severity {severity!r} is unusable: it must be exactly one of "
            f"{', '.join(LEVELS)} - one lowercase word, no punctuation or explanation, "
            f"because the next step keys off this string. Expected {gold.severity!r}."
        )
    elif severity != gold.severity:
        notes.append(
            f"Severity {severity!r} is wrong; the correct label is "
            f"{gold.severity!r}. {RUBRIC}"
        )
    else:
        score += 0.5
        notes.append(f"Severity {severity!r} is correct.")

    wanted = PRIORITY_FOR[gold.severity]

    if isinstance(priority, bool) or not isinstance(priority, int):
        notes.append(
            f"Priority {priority!r} is not an integer. Return the digit alone. The "
            f"mapping is fixed: {PRIORITY_FOR}, so this note needed {wanted}."
        )
    elif priority != wanted:
        notes.append(
            f"Priority {priority} does not match the required mapping "
            f"{PRIORITY_FOR}; for severity {gold.severity!r} it must be {wanted}."
        )
    else:
        score += 0.5
        notes.append(f"Priority {priority} matches severity {gold.severity!r}.")

    return dspy.Prediction(score=score, feedback=" ".join(notes))


def _graded(note: str, severity: str) -> dspy.Example:
    return dspy.Example(
        note=note, severity=severity, priority=PRIORITY_FOR[severity]
    ).with_inputs("note")


TRAINSET = [
    _graded("Checkout returns HTTP 500 for every customer in eu-west-1.", "high"),
    _graded("Order confirmation emails have been queued 40 minutes, none sent.", "high"),
    _graded(
        "The nightly revenue report landed four hours late; nobody saw stale data.",
        "medium",
    ),
    _graded("Internal admin search takes 12 seconds; only staff are affected.", "medium"),
    _graded("The marketing site footer still shows last year's copyright.", "low"),
]

VALSET = [
    _graded("Image uploads fail for all mobile users with a 413 error.", "high"),
    _graded(
        "Search autocomplete is 2s slower than usual but still returns results.", "medium"
    ),
    _graded("A tooltip on the settings page has a missing translation string.", "low"),
    _graded(
        "Billing exports to the finance bucket stopped overnight; no customer impact.",
        "medium",
    ),
]
