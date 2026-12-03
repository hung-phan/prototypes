"""The RLM and Flex demos: the scoring, the layout, and what the verdict claims.

The model calls are injected, because what is worth testing here is whether the surface
tells the truth about the numbers - not whether an RLM loop still works, which the
skip-gated live tests cover.
"""

import json
from types import SimpleNamespace

import dspy
import pytest

from dspy_bedrock.a2ui_render import RENDERABLE, Surface
from dspy_bedrock.compose import blocks_to_surface
from dspy_bedrock.scenarios import FOOTERS, build_tickets, ground_truth
from dspy_bedrock.showcase import _money, _rlm_verdict, run_flex, run_rlm

TRUTH = ground_truth(build_tickets())


class Answers(dspy.Module):
    """Stands in for RLM or for the one-prompt baseline."""

    def __init__(
        self, region: str, median: object, theme: str = "a shared cause"
    ) -> None:
        super().__init__()
        self._reply = dspy.Prediction(
            slowest_region=region, median_minutes=median, common_theme=theme
        )

    async def acall(self, **kwargs):  # type: ignore[override]
        return self._reply


def surface_of(scored) -> list[dict]:
    tree = blocks_to_surface(
        SimpleNamespace(blocks=scored.blocks, severity="", source="")
    )

    return json.loads(tree.to_json())


# --------------------------------------------------------------- the verdict


@pytest.mark.parametrize(
    ("rlm_exact", "flat_exact", "expected"),
    [
        (True, False, "RLM reported the median exactly"),
        (True, True, "Both got it exactly this run"),
        (False, True, "The single prompt won this run"),
        (False, False, "Neither matched the real median"),
    ],
)
def test_the_verdict_states_what_actually_happened(rlm_exact, flat_exact, expected):
    """Including the two runs where RLM does not win. A demo that can only report a win
    is an advert, and this one is scored against a known answer precisely so it cannot
    be one."""
    verdict = {"one prompt": {"median": 500.0}}

    assert expected in _rlm_verdict(rlm_exact, flat_exact, verdict, 572.0)


def test_the_verdict_survives_a_baseline_that_reported_no_number():
    verdict = {"one prompt": {"median": None}}

    assert "—" in _rlm_verdict(True, False, verdict, 572.0)


@pytest.mark.parametrize(
    ("cents", "shown"),
    [(123456, "1234.56"), (0, "0.00"), (5, "0.05"), (-93456, "-934.56")],
)
def test_money_is_formatted_from_integer_cents(cents, shown):
    assert _money(cents) == shown


# ------------------------------------------------------------------ the RLM demo


async def test_rlm_scores_an_exact_answer_as_exact():
    scored = await run_rlm(
        narrow=Answers(TRUTH.slowest_region, TRUTH.median_minutes),
        flat=Answers(TRUTH.slowest_region, TRUTH.median_minutes - 23),
    )

    assert scored.verdict["rlm"]["exact"] is True
    assert scored.verdict["one prompt"]["exact"] is False
    assert scored.verdict["median"] == TRUTH.median_minutes


async def test_rlm_reports_the_drift_when_the_baseline_misses():
    scored = await run_rlm(
        narrow=Answers(TRUTH.slowest_region, TRUTH.median_minutes),
        flat=Answers(TRUTH.slowest_region, TRUTH.median_minutes - 23),
    )
    texts = [e["text"] for e in surface_of(scored) if e["component"] == "Text"]

    assert any("23 min out" in t for t in texts)
    assert any("23 minutes out" in t for t in texts)


@pytest.mark.parametrize("median", ["not a number", None, object()])
async def test_a_baseline_that_reports_no_usable_median_is_shown_as_unknown(median):
    """The model is asked for a number and is not trusted to return one."""
    scored = await run_rlm(
        narrow=Answers(TRUTH.slowest_region, TRUTH.median_minutes),
        flat=Answers("", median),
    )

    assert scored.verdict["one prompt"]["median"] is None
    assert scored.verdict["one prompt"]["exact"] is False


async def test_the_rlm_surface_carries_the_three_way_comparison():
    scored = await run_rlm(
        narrow=Answers(TRUTH.slowest_region, TRUTH.median_minutes),
        flat=Answers("us-east-1", 120.0),
    )
    components = surface_of(scored)
    tabs = next(e for e in components if e["component"] == "Tabs")

    assert [tab["title"] for tab in tabs["tabs"]] == [
        "dspy.RLM",
        "One prompt",
        "The real answer",
    ]


async def test_the_rlm_surface_resolves_with_nothing_unsupported():
    scored = await run_rlm(
        narrow=Answers(TRUTH.slowest_region, TRUTH.median_minutes),
        flat=Answers(TRUTH.slowest_region, 500.0),
    )
    surface = Surface.from_event_value(
        {"components": surface_of(scored), "surface_id": "rlm"}
    )

    assert surface.unsupported == ()
    assert {e["component"] for e in surface_of(scored)} <= set(RENDERABLE)


async def test_the_rlm_surface_names_the_corpus_it_was_asked_about():
    """The claim depends on the size of the prompt, so the size is on screen."""
    scored = await run_rlm(
        narrow=Answers(TRUTH.slowest_region, TRUTH.median_minutes),
        flat=Answers(TRUTH.slowest_region, 500.0),
        sub_model="stub-sub-model",
    )
    texts = [e["text"] for e in surface_of(scored) if e["component"] == "Text"]

    assert any("1,200" in t for t in texts)
    assert any("stub-sub-model" in t for t in texts)


# ----------------------------------------------------------------- the Flex demo


class Parses:
    """Stands in for dspy.Flex, which is sync and has no aforward in 3.5."""

    def __init__(self, replies: list[tuple[int | None, str]]) -> None:
        self._replies: dict[str, tuple[int | None, str]] = dict(
            zip([footer.strip() for footer in FOOTERS], replies, strict=True)
        )

    def __call__(self, footer: str):
        cents, currency = self._replies[footer.strip()]

        return dspy.Prediction(total_cents=cents, currency=currency)

    def named_predictors(self):
        return []


async def test_flex_agreeing_with_the_rule_scores_as_full_agreement():
    scored = await run_flex(
        program=Parses([(123456, "EUR"), (123456, "USD"), (93456, "USD")])
    )

    assert scored.verdict == {
        "agreed": 3,
        "footers": 3,
        "named_predictors": 0,
        "cases": scored.verdict["cases"],
    }
    assert scored.verdict["agreed"] == len(FOOTERS)


async def test_a_wrong_amount_or_currency_counts_as_disagreement():
    scored = await run_flex(
        program=Parses([(123456, "USD"), (999, "USD"), (93456, "USD")])
    )

    assert scored.verdict["agreed"] == 1
    texts = [e["text"] for e in surface_of(scored) if e["component"] == "Text"]

    assert any("1 of 3" in t for t in texts)


async def test_the_flex_gauge_reports_the_agreement_rate():
    scored = await run_flex(
        program=Parses([(123456, "EUR"), (999, "USD"), (93456, "USD")])
    )
    slider = next(e for e in surface_of(scored) if e["component"] == "Slider")

    assert slider["value"] == round(2 / 3 * 100)


async def test_a_flex_reply_with_no_amount_is_shown_rather_than_crashing():
    scored = await run_flex(program=Parses([(None, ""), (123456, "USD"), (93456, "USD")]))
    texts = [e["text"] for e in surface_of(scored) if e["component"] == "Text"]

    assert scored.verdict["agreed"] == 2
    assert any("0.00" in t and "—" in t for t in texts)


async def test_the_flex_surface_has_one_tab_per_footer():
    scored = await run_flex(
        program=Parses([(123456, "EUR"), (123456, "USD"), (93456, "USD")])
    )
    tabs = next(e for e in surface_of(scored) if e["component"] == "Tabs")

    assert [tab["title"] for tab in tabs["tabs"]] == [
        "European",
        "US symbol",
        "Credit note",
    ]


async def test_the_flex_surface_resolves_with_nothing_unsupported():
    scored = await run_flex(
        program=Parses([(123456, "EUR"), (123456, "USD"), (93456, "USD")])
    )
    surface = Surface.from_event_value(
        {"components": surface_of(scored), "surface_id": "flex"}
    )

    assert surface.unsupported == ()


async def test_the_real_baseline_is_built_when_only_rlm_is_injected():
    """Covers the branch that constructs the sub-model LM and the one-prompt baseline:
    RLM itself is stubbed, so no sandbox loop runs, but dspy.Predict really answers."""
    pytest.importorskip("litellm", reason="needs `uv sync --extra litellm`")

    from dspy_bedrock.config import Settings

    # run_rlm pins JSONAdapter (see its docstring), so the reply has to be JSON
    reply = json.dumps(
        {
            "slowest_region": TRUTH.slowest_region,
            "median_minutes": 491,
            "common_theme": "an expired certificate",
        }
    )
    lm = dspy.LM(
        "bedrock/amazon.nova-lite-v1:0",
        engine="litellm",
        aws_region_name="us-east-1",
        max_tokens=512,
        cache=False,
        mock_response=reply,
    )

    with dspy.context(lm=lm):
        scored = await run_rlm(
            Settings(profile="p", region="us-east-1"),
            narrow=Answers(TRUTH.slowest_region, TRUTH.median_minutes),
        )

    assert scored.verdict["rlm"]["exact"] is True
    assert scored.verdict["one prompt"]["median"] == 491.0
    assert scored.verdict["one prompt"]["exact"] is False

    texts = [e["text"] for e in surface_of(scored) if e["component"] == "Text"]

    # the sub-model named on screen is the one actually constructed for RLM, which is
    # SUB_MODEL_ID and not the ambient LM the baseline answered on
    from dspy_bedrock.config import SUB_MODEL_ID

    assert any(SUB_MODEL_ID in t for t in texts)
