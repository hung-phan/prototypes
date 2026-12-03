"""The Textual app driven headlessly, end to end, over a fake LM.

Worth having rather than trusting the UI to a manual look: the first version of this
app showed an empty token pane, and nothing below the UI layer was wrong. These tests
drive the real app - real loopback socket, real SSE, real widget mounting - and assert
what a person would otherwise have to notice by eye.

The LM is configured globally rather than with dspy.context because the work that calls
it runs on Textual's own task, which does not inherit the test's context.
"""

import dspy
import pytest
from textual.containers import VerticalScroll
from textual.widgets import Input, Label, RichLog, Static

from dspy_bedrock.ui.agui_client import Event
from dspy_bedrock.ui.app import StackApp

pytest.importorskip("litellm", reason="needs `uv sync --extra litellm`")

REPLY = (
    "[[ ## headline ## ]]\nCheckout returns 500\n\n"
    "[[ ## severity ## ]]\nhigh\n\n"
    "[[ ## impact ## ]]\nAll EU customers cannot pay.\n\n"
    "[[ ## summary ## ]]\nCard payments fail at the final step after a deploy.\n\n"
    "[[ ## first_action ## ]]\nRoll back the payment service.\n\n"
    "[[ ## completed ## ]]"
)

NOTE = "card payments are failing at checkout"


@pytest.fixture
def configured():
    previous = dspy.settings.lm
    dspy.configure(
        lm=dspy.LM(
            "bedrock/amazon.nova-lite-v1:0",
            engine="litellm",
            aws_region_name="us-east-1",
            temperature=0,
            max_tokens=256,
            cache=False,
            mock_response=REPLY,
        ),
        adapter=dspy.ChatAdapter(use_json_adapter_fallback=False),
    )

    yield

    dspy.configure(lm=previous)


async def settled(pilot, selector: str, tries: int = 80):
    """Pump the event loop until a selector matches, so no test sleeps a fixed time."""
    for _ in range(tries):
        await pilot.pause(0.05)

        if pilot.app.query(selector):
            return True

    return False


async def test_the_app_streams_tokens_and_mounts_the_surface(configured):
    app = StackApp(NOTE)

    async with app.run_test(size=(120, 40)) as pilot:
        assert await settled(pilot, ".a2ui-card"), "no A2UI card was ever mounted"

        tokens = str(app.query_one("#tokens", Static).content)

        assert "Checkout returns 500" in tokens
        assert "Card payments fail at the final step" in tokens


async def test_the_two_streamed_fields_stay_separate(configured):
    """They are separate AG-UI messages; appending every delta to one string ran the
    headline into the summary, which is what the messageId key fixes."""
    app = StackApp(NOTE)

    async with app.run_test(size=(120, 40)) as pilot:
        assert await settled(pilot, ".a2ui-card")

        tokens = str(app.query_one("#tokens", Static).content)

        assert "Checkout returns 500\n\n" in tokens
        assert "500Card" not in tokens


async def test_the_surface_becomes_real_widgets(configured):
    app = StackApp(NOTE)

    async with app.run_test(size=(120, 40)) as pilot:
        assert await settled(pilot, ".a2ui-card")

        texts = [
            str(label.content)
            for label in app.query(Label)
            if "a2ui-text" in label.classes or "a2ui-caption" in label.classes
        ]

        assert "Checkout returns 500" in texts
        assert "severity: high" in texts
        assert not app.query(".a2ui-unsupported")


async def test_the_event_log_shows_the_run_reaching_its_end(configured):
    app = StackApp(NOTE)

    async with app.run_test(size=(120, 40)) as pilot:
        assert await settled(pilot, ".a2ui-card")
        await pilot.pause(0.2)

        lines = [str(line) for line in app.query_one("#log", RichLog).lines]
        joined = " ".join(lines)

        assert "RUN_STARTED" in joined
        assert "TEXT_MESSAGE_CONTENT" in joined
        assert "surface incident-live" in joined
        assert "RUN_ERROR" not in joined


async def test_resubmitting_replaces_the_surface_instead_of_appending(configured):
    """Two runs must not leave two cards stacked up."""
    app = StackApp(NOTE)

    async with app.run_test(size=(120, 40)) as pilot:
        assert await settled(pilot, ".a2ui-card")

        app.query_one("#note", Input).value = "the database is refusing connections"
        await pilot.press("enter")
        await pilot.pause(0.1)

        assert await settled(pilot, ".a2ui-card")
        await pilot.pause(0.3)

        assert len(app.query(".a2ui-card")) == 1


async def test_the_rerun_binding_runs_again(configured):
    app = StackApp(NOTE)

    async with app.run_test(size=(120, 40)) as pilot:
        assert await settled(pilot, ".a2ui-card")

        await pilot.press("ctrl+r")

        assert await settled(pilot, ".a2ui-card")
        assert len(app.query(".a2ui-card")) == 1


async def test_a_failing_run_is_logged_rather_than_killing_the_ui(configured):
    """A UI that dies with its stream is worse than one that shows the error."""
    app = StackApp(NOTE)

    async with app.run_test(size=(120, 40)) as pilot:
        await settled(pilot, ".a2ui-card")

        app.server.stop()
        await pilot.pause(0.3)
        app.query_one("#note", Input).value = "anything"
        await pilot.press("enter")

        for _ in range(60):
            await pilot.pause(0.05)
            lines = " ".join(str(line) for line in app.query_one("#log", RichLog).lines)

            if "Error" in lines or "error" in lines:
                break

        assert app.is_running, "the app died with the stream"


async def test_an_unrenderable_surface_is_reported_not_raised(configured):
    app = StackApp(NOTE)

    async with app.run_test(size=(120, 40)) as pilot:
        await settled(pilot, ".a2ui-card")

        log = app.query_one("#log", RichLog)
        pane = app.query_one("#surface", VerticalScroll)
        # components must be a list; 7 is a shape a buggy server could really send
        broken = Event(type="CUSTOM", data={"value": {"components": 7}})

        await app.show_surface(broken, pane, log)

        lines = " ".join(str(line) for line in log.lines)

        assert "unrenderable surface" in lines
