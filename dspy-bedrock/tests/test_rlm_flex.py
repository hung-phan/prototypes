"""Tests for the RLM and Flex examples. No AWS calls, no Deno, no spend.

What is genuinely testable here, and what is not:

  - The pure helpers (record generation, ground truth, money parsing, label picking) are
    tested directly. They are the part of each example that can be wrong silently.
  - Module construction and budgets are tested, because `dspy.RLM` and `dspy.Flex` both
    build fully without an LM, without credentials and without an interpreter. Only
    `forward` needs those.
  - The Deno preflight is tested by making resolution fail, so the no-Deno path is
    checked on a machine that has Deno and on one that does not.
  - Actually running either module needs Deno (the REPL / module_src interpreter) and
    Bedrock (real LM calls, real money). Those are skipped, not faked: a fake
    `forward` would assert that our mock works, not that RLM works.
"""

import importlib.util
import sys
import warnings
from pathlib import Path

import dspy
import pytest

from dspy_bedrock.config import ConfigError

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def _example(name: str):
    """Import an example by path. They are scripts, not a package, and everything that
    touches config or the network lives behind `main()`."""
    spec = importlib.util.spec_from_file_location(name, EXAMPLES / f"{name}.py")

    assert spec and spec.loader

    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)

    return module


rlm_example = _example("rlm_large_context")
flex_example = _example("flex_optimizable_code")

BOTH_EXAMPLES = pytest.mark.parametrize(
    "module", [rlm_example, flex_example], ids=["rlm", "flex"]
)


class UnusedEngine:
    """Satisfies dspy.LM's "engines must implement complete" check without a provider.
    Nothing here runs a forward pass, so a call would mean a test is wrong."""

    def complete(self, request):
        raise AssertionError("these tests must never reach a provider")


def _raiser(error):
    def raise_it(*_, **__):
        raise error

    return raise_it


DENO_VERSION = rlm_example.deno_version()
needs_deno = pytest.mark.skipif(
    DENO_VERSION is None,
    reason="needs Deno: dspy.PythonInterpreter runs RLM's REPL and Flex's module_src "
    "inside it. Install with `uv add 'dspy[deno]'`.",
)
needs_bedrock = pytest.mark.skip(
    reason="needs real Bedrock credentials and spends money; run the example scripts by "
    "hand instead"
)


# --- the RLM example's pure helpers ------------------------------------------------


def test_tickets_are_deterministic_so_ground_truth_is_the_real_answer():
    assert rlm_example.build_tickets(50) == rlm_example.build_tickets(50)


def test_tickets_are_generated_at_the_requested_size():
    assert len(rlm_example.build_tickets(37)) == 37


def test_the_slow_region_really_is_the_slowest_by_median():
    from dspy_bedrock.scenarios import SLOW_REGION

    truth = rlm_example.ground_truth(rlm_example.build_tickets())
    medians = truth.medians_by_region

    assert truth.slowest_region == SLOW_REGION
    # the planted signal has to dominate, or the task has no checkable answer
    assert medians[SLOW_REGION] > 2 * max(
        value for region, value in medians.items() if region != SLOW_REGION
    )


def test_the_needle_is_a_p1_in_the_slow_region_with_the_planted_cause():
    from dspy_bedrock.scenarios import SLOW_CAUSE, SLOW_REGION

    slowest = rlm_example.ground_truth(rlm_example.build_tickets()).slowest_ticket

    assert slowest.severity == "P1"
    assert slowest.region == SLOW_REGION
    assert slowest.summary == SLOW_CAUSE


def test_rendered_records_are_one_parseable_line_each():
    tickets = rlm_example.build_tickets(20)
    lines = rlm_example.render(tickets).splitlines()

    assert len(lines) == 20
    assert all(line.count(" | ") == 5 for line in lines)
    assert f"minutes_to_close={tickets[0].minutes_to_close}" in lines[0]


def test_the_full_corpus_is_too_big_to_want_in_a_prompt():
    # the premise of the whole example; if this shrinks, the contrast stops being real
    assert len(rlm_example.render(rlm_example.build_tickets())) > 100_000


# --- the Flex example's pure helpers -----------------------------------------------


@pytest.mark.parametrize(
    ("text", "cents"),
    [
        ("$1,234.56", 123456),
        ("1.234,56 EUR", 123456),  # European convention, the case a prompt gets wrong
        ("USD 1 234.56", 123456),  # space as thousands separator
        ("12,34 €", 1234),
        ("0,00", 0),
        ("99.5", 9950),  # one fractional digit, not a thousands separator
        ("1 234", 123400),  # no fractional part at all
        ("1.234", 123400),  # ambiguous by nature; documented as a shortcut
        ("(123.45)", -12345),  # parentheses mean a credit
        ("-45,00 GBP", -4500),
    ],
)
def test_amounts_parse_to_exact_cents(text, cents):
    assert flex_example.parse_amount_cents(text) == cents


def test_a_line_with_no_amount_is_refused_rather_than_guessed():
    with pytest.raises(ValueError, match="no amount"):
        flex_example.parse_amount_cents("Balance Due: see attached")


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("1.234,56 EUR", "EUR"),
        ("$9.99", "USD"),
        ("12,34 €", "EUR"),
        ("TOTAL DUE: 100 EUR", "EUR"),  # not "DUE"
        ("9.99", "XXX"),
    ],
)
def test_currency_comes_from_a_symbol_or_a_bare_code(text, code):
    assert flex_example.detect_currency(text) == code


@pytest.mark.parametrize(("index", "cents"), [(0, 123456), (1, 123456), (2, 93456)])
def test_every_sample_footer_resolves_to_its_grand_total(index, cents):
    footer = flex_example.FOOTERS[index]

    assert flex_example.parse_amount_cents(flex_example.grand_total_line(footer)) == cents


@pytest.mark.parametrize(
    "line",
    ["Subtotal: 1.100,00 EUR", "Total Tax: 134,56 EUR", "Total Shipping: 0,00 EUR"],
)
def test_lookalike_lines_are_never_taken_as_the_grand_total(line):
    footer = f"{line}\nTotal Due: 1.234,56 EUR"

    assert flex_example.grand_total_line(footer) == "Total Due: 1.234,56 EUR"


def test_a_trailing_note_on_the_total_line_does_not_disqualify_it():
    footer = "Subtotal: 100,00 EUR\nTotal Due: 1.234,56 EUR (incl. tax)"

    assert flex_example.grand_total_line(footer).startswith("Total Due")


def test_a_footer_with_no_total_is_refused_rather_than_guessed():
    with pytest.raises(ValueError, match="no grand total"):
        flex_example.grand_total_line("Items: 12,00 EUR\nShipping: 3,00 EUR")


# --- the Deno preflight -----------------------------------------------------------
#
# Each example carries its own copy of deno_version()/DENO_MISSING so it stands
# alone as a file you can read or copy; these run against both copies so the two
# cannot drift apart.


@BOTH_EXAMPLES
def test_no_deno_anywhere_reports_as_absent_rather_than_raising(module, monkeypatch):
    monkeypatch.setattr(module.shutil, "which", lambda _: None)
    monkeypatch.setitem(sys.modules, "deno", None)  # makes `from deno import ...` fail

    assert module.deno_version() is None


@BOTH_EXAMPLES
def test_an_unusable_deno_reports_as_absent(module, monkeypatch):
    monkeypatch.setattr(module.shutil, "which", lambda _: "/usr/bin/deno")
    monkeypatch.setattr(module.subprocess, "run", _raiser(OSError("no such binary")))

    assert module.deno_version() is None


@BOTH_EXAMPLES
def test_the_missing_deno_message_names_how_to_install_it(module):
    message = module.DENO_MISSING

    assert "dspy[deno]" in message
    assert "https://deno.land/install.sh" in message
    # LocalInterpreter is mentioned, but only with its hazard attached
    assert "not a sandbox" in message


@BOTH_EXAMPLES
def test_the_examples_exit_cleanly_when_deno_is_missing(module, monkeypatch, capsys):
    monkeypatch.setattr(module, "deno_version", lambda: None)

    with pytest.raises(SystemExit) as exit_info:
        module.main()

    assert exit_info.value.code == module.DENO_MISSING
    # whatever each example can teach for free must already have been printed
    assert capsys.readouterr().out.strip()


@BOTH_EXAMPLES
def test_the_examples_exit_cleanly_when_the_env_file_is_missing(module, monkeypatch):
    monkeypatch.setattr(module, "deno_version", lambda: "deno 2.5.0")
    monkeypatch.setattr(
        module, "load", _raiser(ConfigError("BEDROCK_MODEL_ID is not set. Copy ..."))
    )

    with pytest.raises(SystemExit) as exit_info:
        module.main()

    # config.load's own message, not a traceback
    assert "BEDROCK_MODEL_ID" in str(exit_info.value.code)


# --- module construction and budgets ----------------------------------------------


def test_rlm_builds_with_the_declared_budgets_and_no_lm_or_interpreter():
    rlm = dspy.RLM(rlm_example.SupportAudit, max_iters=8, max_llm_calls=6)

    assert rlm.max_iters == 8
    assert rlm.max_llm_calls == 6
    assert rlm.signature is rlm_example.SupportAudit
    assert list(rlm_example.SupportAudit.input_fields) == ["records", "question"]
    assert list(rlm_example.SupportAudit.output_fields) == [
        "slowest_region",
        "median_minutes",
        "common_theme",
    ]


def test_rlms_sub_lm_is_separate_from_the_main_lm():
    # deliberately not the project's own engine: this test only needs an LM identity,
    # so it should not break every time dspy_bedrock.engine's constructor changes
    sub = dspy.LM("sub-model", engine=UnusedEngine())
    rlm = dspy.RLM(rlm_example.SupportAudit, sub_lm=sub)

    assert rlm.sub_lm is sub


def test_the_rlm_signature_avoids_the_output_types_rlm_warns_about():
    # dspy.RLM warns that Noul, Choice and Score outputs decode inconsistently; this
    # turns that warning into a failure so the signature cannot quietly acquire one
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "error", message=".*Noul, Choice, and Score.*", category=UserWarning
        )
        dspy.RLM(rlm_example.SupportAudit)


def test_flex_starts_from_a_single_predict_baseline():
    source = dspy.Flex(flex_example.InvoiceTotal, max_predictor_calls=8).module_src

    assert source is not None  # bound at construction, before any optimization
    assert "dspy.Predict(" in source
    assert "dspy.RLM(" not in source  # that is the baseline you get with tools=
    assert "class InvoiceTotalModule(dspy.Module)" in source


def test_flex_has_no_prompts_to_tune_because_its_source_is_the_update_unit():
    flex = dspy.Flex(flex_example.InvoiceTotal)

    assert flex.named_predictors() == []
    assert flex.module_src is not None


def test_flex_carries_the_predictor_call_ceiling_it_was_given():
    # private attribute because Flex exposes no public accessor for the ceiling
    assert (
        dspy.Flex(flex_example.InvoiceTotal, max_predictor_calls=8)._max_predictor_calls
        == 8
    )


# --- what cannot be tested here ---------------------------------------------------


@needs_deno
@needs_bedrock
@BOTH_EXAMPLES
def test_the_examples_run_end_to_end(module):
    """The only check that would exercise RLM and Flex for real, and it cannot run in
    CI: the interpreter needs Deno and every iteration is a paid Bedrock call. Run
    `uv run python examples/<name>.py` by hand instead and compare the output against
    the ground truth each script prints for itself."""
    module.main()
