"""The LangGraph graph: two async DSPy nodes in sequence, driven over a fake LM."""

from typing import Any

import dspy
import pytest

from dspy_bedrock.graph import CritiqueModule, DraftModule, build_graph

pytest.importorskip("litellm", reason="needs `uv sync --extra litellm`")


def fake_lm(answer: str) -> dspy.LM:
    """litellm's own mock_response: no AWS, no spend, no custom engine."""
    return dspy.LM(
        "bedrock/amazon.nova-lite-v1:0",
        engine="litellm",
        aws_region_name="us-east-1",
        temperature=0,
        max_tokens=64,
        cache=False,
        mock_response=answer,
    )


ANSWER = "[[ ## answer ## ]]\nPooling reuses sockets.\n\n[[ ## completed ## ]]"
VERDICT = "[[ ## verdict ## ]]\nAdequate but terse.\n\n[[ ## completed ## ]]"


async def test_both_node_modules_are_async_only():
    """They define aforward and no forward, which is what makes them unusable by a
    sync optimizer - the constraint behind any sync shim."""
    for module in (DraftModule(), CritiqueModule()):
        assert hasattr(module, "aforward")
        assert not hasattr(module, "forward")


class StubDraft(dspy.Module):
    async def aforward(self, question: str, **kwargs) -> dspy.Prediction:
        return dspy.Prediction(answer=f"drafted:{question}")


class StubCritique(dspy.Module):
    def __init__(self) -> None:
        super().__init__()
        self.seen: list[tuple[str, str]] = []

    async def aforward(self, question: str, answer: str) -> dspy.Prediction:
        self.seen.append((question, answer))

        return dspy.Prediction(verdict="adequate")


async def test_the_graph_runs_draft_then_critique_passing_the_draft_along():
    critique = StubCritique()
    graph = build_graph(draft=StubDraft(), critique=critique)

    result = await graph.ainvoke({"question": "why pool connections?"})

    assert result["answer"] == "drafted:why pool connections?"
    assert result["verdict"] == "adequate"
    # the critique node must have received the draft, not just the question
    assert critique.seen == [("why pool connections?", "drafted:why pool connections?")]


async def test_the_graph_has_no_sync_entry_point():
    """Every node is async, so invoke() cannot work - ainvoke is the only way in."""
    graph = build_graph(draft=StubDraft(), critique=StubCritique())

    with pytest.raises(Exception):  # noqa: B017 - langgraph wraps the node failure
        graph.invoke({"question": "q"})


async def test_a_node_module_can_be_awaited_directly():
    with dspy.context(
        lm=fake_lm(ANSWER), adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)
    ):
        prediction = await DraftModule().acall(question="why pool?")

    assert prediction.answer == "Pooling reuses sockets."


async def test_a_sync_call_on_an_async_only_module_fails_loudly():
    """There is no asyncify fallback in 3.5: __call__ needs forward, which these
    modules deliberately do not have."""
    with pytest.raises(AttributeError, match="forward"):
        DraftModule()(question="why pool?")


async def test_the_real_critique_module_runs_over_an_lm():
    """CritiqueModule.aforward is otherwise only exercised through a stub, so the
    two-input signature call it makes is never checked."""
    with dspy.context(
        lm=fake_lm(VERDICT), adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)
    ):
        prediction = await CritiqueModule().acall(
            question="why pool?", answer="Pooling reuses sockets."
        )

    assert prediction.verdict == "Adequate but terse."


class Pinned(dspy.Module):
    """One node with its own LM, so two signatures can be driven in one graph run."""

    def __init__(self, signature: type[dspy.Signature], reply: str) -> None:
        super().__init__()
        self.predict = dspy.Predict(signature)
        self.lm = fake_lm(reply)

    async def aforward(self, **kwargs) -> dspy.Prediction:
        with dspy.context(lm=self.lm):
            return await self.predict.acall(**kwargs)


def built_graph() -> Any:
    from dspy_bedrock.graph import Critique, Draft

    return build_graph(
        draft=Pinned(Draft, ANSWER_LONG), critique=Pinned(Critique, VERDICT_LONG)
    )


ANSWER_LONG = (
    "[[ ## answer ## ]]\nPooling reuses established sockets, so a request skips the "
    "TCP and TLS handshakes that dominate tail latency.\n\n[[ ## completed ## ]]"
)
VERDICT_LONG = (
    "[[ ## verdict ## ]]\nAdequate on mechanism but it never quantifies the saving, "
    "which is the part a reader needs.\n\n[[ ## completed ## ]]"
)


async def customs_from(graph: Any) -> list[dict[str, str]]:
    seen: list[dict[str, str]] = []

    with dspy.context(adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)):
        async for mode, payload in graph.astream(
            {"question": "why pool connections?"}, stream_mode=["custom", "values"]
        ):
            if mode == "custom":
                seen.append(payload)

    return seen


async def test_each_node_streams_its_field_down_the_custom_channel():
    """The point of the change: tokens, not two finished blocks after everything."""
    customs = await customs_from(built_graph())
    per_field: dict[str, int] = {}

    for event in customs:
        per_field[event["field"]] = per_field.get(event["field"], 0) + 1

    assert sorted(per_field) == ["answer", "verdict"]
    assert per_field["answer"] > 1, f"answer arrived whole, not streamed: {per_field}"
    assert per_field["verdict"] > 1, f"verdict arrived whole, not streamed: {per_field}"


async def test_the_draft_finishes_streaming_before_the_critique_starts():
    """Deterministic stand-in for 'the user sees tokens early': every answer delta
    precedes the first verdict delta, so the draft is not held back to the end."""
    fields = [event["field"] for event in await customs_from(built_graph())]
    first_verdict = fields.index("verdict")

    assert set(fields[:first_verdict]) == {"answer"}
    assert set(fields[first_verdict:]) == {"verdict"}


async def test_a_field_that_streams_nothing_still_reaches_the_client_whole():
    """A cached call emits no deltas. Without the fallback the pane would stay blank,
    which is worse than the unstreamed text it replaced."""
    customs = await customs_from(build_graph(draft=StubDraft(), critique=StubCritique()))

    assert customs == [
        {"field": "answer", "delta": "drafted:why pool connections?"},
        {"field": "verdict", "delta": "adequate"},
    ]
