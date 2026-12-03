"""RLM and Flex as browsable demos, scored rather than asserted.

Both are interesting for the same reason and neither is interesting on its own: the
comparison is the demo. RLM is worth the extra calls only if it beats one big prompt,
and Flex is worth anything only if its code matches a hand-written baseline. So each
route runs *both* sides and shows them beside the real answer, which this package can
compute because ``scenarios`` plants the signal deterministically.

Two DSPy 3.5 facts shape the code here:

* **RLM needs a JSON adapter.** ``configure_litellm`` installs
  ``ChatAdapter(use_json_adapter_fallback=False)``, which is right for every other
  route, but RLM's internal signature asks the model for code and the newer models
  answer with a bare ```python block carrying no ``[[ ## field ## ]]`` markers - so the
  strict ChatAdapter raises ``AdapterParseError`` before any code runs. Leaving the
  fallback on works but costs two calls (the failed parse, then the retry); naming
  ``JSONAdapter`` directly costs one. Measured: 7.7s against 12.4s.
* **Flex has no ``aforward``.** RLM does, so its two sides run concurrently under
  ``asyncio.gather``. Flex is sync only, so its footers go through
  ``asyncio.to_thread`` - which is the honest way to keep a sync module off the event
  loop rather than pretending it is async.

The surfaces here are built by *this code*, not by a model. That is the same path the
triage demo uses, and the point of putting RLM and Flex on it: the thing under
demonstration is the reasoning, so the layout should not also be a variable.
"""

import asyncio
from dataclasses import dataclass
from typing import Any

import dspy

from dspy_bedrock.compose import (
    Block,
    Callout,
    Fact,
    Facts,
    Gauge,
    Heading,
    Note,
    Panel,
    Panels,
    Prose,
    Split,
)
from dspy_bedrock.config import SUB_MODEL_ID, Settings
from dspy_bedrock.scenarios import (
    FOOTERS,
    QUESTION,
    InvoiceTotal,
    SupportAudit,
    build_tickets,
    detect_currency,
    grand_total_line,
    ground_truth,
    parse_amount_cents,
    render,
)


@dataclass(frozen=True)
class Scored:
    """What a demo produced: the blocks to draw, and the numbers to assert on."""

    blocks: list[Block]
    verdict: dict[str, Any]


def _money(cents: int) -> str:
    """Integer cents to a decimal string. Credits are negative, and floor division on a
    negative rounds the wrong way: -93456 // 100 is -935, not -934."""
    whole, part = divmod(abs(cents), 100)

    return f"{'-' if cents < 0 else ''}{whole}.{part:02d}"


async def run_rlm(
    settings: Settings | None = None,
    *,
    narrow: Any | None = None,
    flat: Any | None = None,
    sub_model: str = SUB_MODEL_ID,
) -> Scored:
    """One question over 1,200 records, answered twice and scored against the truth.

    ``narrow`` and ``flat`` are injectable for the same reason ``build_graph``'s nodes
    are: the scoring and the layout are worth testing without spending an RLM loop.
    """
    tickets = build_tickets()
    records = render(tickets)
    truth = ground_truth(tickets)

    if narrow is None or flat is None:
        from dspy_bedrock.lm import bedrock_lm_via_litellm

        sub = bedrock_lm_via_litellm(
            settings, model_id=sub_model, cache=False, max_tokens=2048
        )
        narrow = narrow or dspy.RLM(SupportAudit, sub_lm=sub, max_iters=12)
        flat = flat or dspy.Predict(SupportAudit)
        sub_name = str(sub.model)
    else:
        sub_name = sub_model

    # RLM writes code against the records and lets a sub-LLM read only what survived;
    # the baseline gets every record in one prompt. Same question, same corpus.
    with dspy.context(adapter=dspy.JSONAdapter()):
        narrowed, answered = await asyncio.gather(
            narrow.acall(question=QUESTION, records=records),
            flat.acall(question=QUESTION, records=records),
        )

    def answer(prediction: Any) -> tuple[str, float | None, str]:
        region = str(getattr(prediction, "slowest_region", "")).strip()
        theme = str(getattr(prediction, "common_theme", "")).strip()

        raw = getattr(prediction, "median_minutes", None)
        minutes: float | None

        try:
            minutes = float(raw) if isinstance(raw, int | float | str) else None
        except ValueError:
            minutes = None

        return region, minutes, theme

    real_region = truth.slowest_region
    real_median = truth.median_minutes
    rows = []
    verdict: dict[str, Any] = {"median": real_median, "region": real_region}

    for label, prediction in (("rlm", narrowed), ("one prompt", answered)):
        region, minutes, theme = answer(prediction)
        exact = minutes is not None and abs(minutes - real_median) < 0.5
        drift = "—" if minutes is None else f"{abs(minutes - real_median):.0f} min out"

        rows.append(
            Panel(
                title="dspy.RLM" if label == "rlm" else "One prompt",
                body=theme or "(no theme reported)",
                rows=[
                    Fact(label="region", value=region or "—"),
                    Fact(
                        label="median minutes",
                        value="—" if minutes is None else f"{minutes:g}",
                    ),
                    Fact(label="against the truth", value="exact" if exact else drift),
                ],
            )
        )
        verdict[label] = {"region": region, "median": minutes, "exact": exact}

    rows.append(
        Panel(
            title="The real answer",
            body=(
                "Computed in this package from the same records, so neither answer is "
                "being graded by another model."
            ),
            rows=[
                Fact(label="region", value=real_region),
                Fact(label="median minutes", value=f"{real_median:g}"),
                Fact(
                    label="per region",
                    value=", ".join(
                        f"{region} {median:g}"
                        for region, median in sorted(
                            truth.medians_by_region.items(), key=lambda pair: -pair[1]
                        )
                    ),
                ),
            ],
        )
    )

    rlm_exact = verdict["rlm"]["exact"]
    flat_exact = verdict["one prompt"]["exact"]
    blocks: list[Block] = [
        Heading(text="1,200 tickets, one question, two ways to answer it"),
        Note(text=QUESTION),
        Facts(
            rows=[
                Fact(label="records", value=f"{len(tickets):,}"),
                Fact(label="characters in the prompt", value=f"{len(records):,}"),
                Fact(label="RLM sub-model", value=sub_name),
            ]
        ),
        Panels(panels=rows),
        Callout(
            icon="check" if rlm_exact and not flat_exact else "info",
            text=_rlm_verdict(rlm_exact, flat_exact, verdict, real_median),
        ),
        Split(),
        Prose(
            text=(
                "RLM writes Python against the records in a sandbox, runs it, and lets a "
                "sub-LLM read only what survived. The other side puts every record in "
                "one "
                "prompt and asks for a median. Counting is what code is for; a single "
                "prompt is being asked to do arithmetic over 1,200 rows from inside its "
                "own context."
            )
        ),
    ]

    return Scored(blocks=blocks, verdict=verdict)


def _rlm_verdict(
    rlm_exact: bool, flat_exact: bool, verdict: dict[str, Any], real: float
) -> str:
    flat_median = verdict["one prompt"]["median"]
    off = "—" if flat_median is None else f"{abs(flat_median - real):.0f} minutes out"

    if rlm_exact and not flat_exact:
        return (
            f"RLM reported the median exactly. The single prompt was {off}, which is "
            f"the case for RLM in one line."
        )

    if rlm_exact and flat_exact:
        return (
            "Both got it exactly this run. That happens - the point is which one is "
            "reliable, and only one of them computed the answer."
        )

    if not rlm_exact and flat_exact:
        return (
            "The single prompt won this run and RLM did not. Worth keeping visible "
            "rather than re-rolling: RLM writes code, and code can be wrong."
        )

    return "Neither matched the real median this run."


async def run_flex(
    settings: Settings | None = None, *, program: Any | None = None
) -> Scored:
    """Three invoice footers, parsed by Flex and by the Python rule, scored against it."""
    program = program if program is not None else dspy.Flex(InvoiceTotal)
    panels = []
    agreed = 0

    async def one(footer: str) -> tuple[str, dict[str, Any]]:
        line = grand_total_line(footer)
        expected = {
            "total_cents": parse_amount_cents(line),
            "currency": detect_currency(line),
        }

        # Flex has no aforward in 3.5, so it goes to a thread rather than blocking the
        # event loop or being dressed up as async
        prediction = await asyncio.to_thread(program, footer=footer)

        return line, {
            "expected": expected,
            "got": {
                "total_cents": getattr(prediction, "total_cents", None),
                "currency": str(getattr(prediction, "currency", "")).strip(),
            },
        }

    results = await asyncio.gather(*(one(footer) for footer in FOOTERS))

    for index, (line, outcome) in enumerate(results):
        expected, got = outcome["expected"], outcome["got"]
        match = (
            got["total_cents"] == expected["total_cents"]
            and got["currency"] == expected["currency"]
        )
        agreed += int(match)

        panels.append(
            Panel(
                title=["European", "US symbol", "Credit note"][index],
                body=line.strip(),
                rows=[
                    Fact(
                        label="dspy.Flex",
                        value=(
                            f"{_money(got['total_cents'] or 0)} {got['currency'] or '—'}"
                        ),
                    ),
                    Fact(
                        label="the Python rule",
                        value=(
                            f"{_money(expected['total_cents'])} {expected['currency']}"
                        ),
                    ),
                    Fact(label="agree", value="yes" if match else "no"),
                ],
            )
        )

    tunable = len(program.named_predictors())
    blocks: list[Block] = [
        Heading(text="Three invoice footers, two implementations"),
        Note(
            text=(
                "Flex's implementation is optimizable code rather than an optimizable "
                "prompt, so the thing an optimizer would improve is a program."
            )
        ),
        Gauge(
            label="footers where Flex matched the rule",
            value=round(agreed / len(FOOTERS) * 100),
        ),
        Panels(panels=panels),
        Facts(
            rows=[
                Fact(label="footers", value=str(len(FOOTERS))),
                Fact(label="agreed", value=f"{agreed} of {len(FOOTERS)}"),
                Fact(label="named_predictors()", value=str(tunable)),
            ]
        ),
        Callout(
            icon="check" if agreed == len(FOOTERS) else "warning",
            text=(
                f"Flex matched the hand-written rule on {agreed} of {len(FOOTERS)} "
                f"footers. `named_predictors()` is empty, so there is no prompt here to "
                f"tune - which is the whole difference from the other demos."
            ),
        ),
        Split(),
        Prose(
            text=(
                "The hard case is the first one: 1.234,56 and 1,234.56 are the same "
                "amount in different conventions. The Python rule looks at the last "
                "separator and counts the digits after it, which no prompt wording "
                "makes more reliable. Flex is being asked to arrive at that rule."
            )
        ),
    ]

    return Scored(
        blocks=blocks,
        verdict={
            "agreed": agreed,
            "footers": len(FOOTERS),
            "named_predictors": tunable,
            "cases": [outcome for _, outcome in results],
        },
    )
