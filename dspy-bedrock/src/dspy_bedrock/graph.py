"""A small LangGraph graph with DSPy modules inside it.

DSPy lives inside node closures rather than as a LangGraph node class, the graph is
fully async, and each node pushes its own tokens out through LangGraph's ``custom``
channel as they arrive.

``custom`` rather than ``astream_events`` on purpose: these nodes call DSPy directly
instead of being LangChain Runnables, so ``astream_events``' automatic ``on_llm_stream``
callbacks would never fire.
"""

from typing import Annotated, Any

import dspy
from dspy.streaming import StreamResponse
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from typing_extensions import TypedDict

from dspy_bedrock.runner import astream


class Draft(dspy.Signature):
    """Answer the question in the context of the conversation so far."""

    history: dspy.History = dspy.InputField(
        desc="earlier turns in this thread; resolve pronouns and follow-ups against it"
    )
    question: str = dspy.InputField()
    answer: str = dspy.OutputField(
        desc="a complete answer, as long as the question needs. If the question is a "
        "follow-up, answer it as one - do not restate the earlier answer. Write plain "
        "prose with blank lines between paragraphs; there is no markdown renderer, so "
        "asterisks and backticks arrive as literal punctuation."
    )


class Critique(dspy.Signature):
    """Judge an answer and say what is missing.

    No history input on purpose: this judges the answer in front of it, and a critic
    that can see the whole thread starts grading the conversation instead.
    """

    question: str = dspy.InputField()
    answer: str = dspy.InputField()
    verdict: str = dspy.OutputField(
        desc="two or three sentences: is the answer adequate, what is missing, and what "
        "would make it right"
    )


class DraftModule(dspy.Module):
    def __init__(self) -> None:
        super().__init__()
        self.predict = dspy.Predict(Draft)

    async def aforward(
        self, question: str, history: dspy.History | None = None
    ) -> dspy.Prediction:
        return await self.predict.acall(
            question=question, history=history or dspy.History(messages=[])
        )


class CritiqueModule(dspy.Module):
    def __init__(self) -> None:
        super().__init__()
        self.predict = dspy.Predict(Critique)

    async def aforward(self, question: str, answer: str) -> dspy.Prediction:
        return await self.predict.acall(question=question, answer=answer)


def _last_write(current: Any, incoming: Any) -> Any:
    return incoming if incoming is not None else current


async def streamed_field(module: dspy.Module, field: str, **inputs: Any) -> str:
    """Push one output field down the custom channel as it arrives, and return it whole.

    LangGraph's writer discards under ``ainvoke``, so one node body serves both an
    invoked graph and a streamed one.
    """
    writer = get_stream_writer()
    streamed = False
    last: Any = None

    async for chunk in astream(module, fields=[("", field)], **inputs):
        if isinstance(chunk, StreamResponse):
            writer({"field": chunk.signature_field_name, "delta": chunk.chunk})
            streamed = True
        else:
            # streamify yields the Prediction last, so whatever ends the stream holds
            # the finished field
            last = chunk

    whole = str(getattr(last, field, "") or "")

    if not streamed and whole:
        # a cached call emits no deltas at all, and nor does a module with no
        # predictor; send the field whole rather than leaving the pane blank
        writer({"field": field, "delta": whole})

    return whole


class ReviewState(TypedDict):
    question: str
    history: dspy.History
    answer: Annotated[str, _last_write]
    verdict: Annotated[str, _last_write]


def build_graph(
    draft: dspy.Module | None = None, critique: dspy.Module | None = None
) -> Any:
    """Two async DSPy nodes in sequence: draft, then critique the draft.

    The modules are injectable so a test can drive the graph without one LM having to
    answer two different signatures.
    """
    draft = draft if draft is not None else DraftModule()
    critique = critique if critique is not None else CritiqueModule()

    async def draft_node(state: ReviewState) -> dict[str, Any]:
        answer = await streamed_field(
            draft,
            "answer",
            question=state["question"],
            history=state.get("history") or dspy.History(messages=[]),
        )

        return {"answer": answer}

    async def critique_node(state: ReviewState) -> dict[str, Any]:
        verdict = await streamed_field(
            critique, "verdict", question=state["question"], answer=state["answer"]
        )

        return {"verdict": verdict}

    # ty does not see a plain TypedDict as satisfying langgraph's TypedDictLikeV1/V2
    # structural bounds; the graph compiles and runs, and the tests cover it
    builder = StateGraph(ReviewState)  # ty: ignore[invalid-argument-type]
    builder.add_node("draft", draft_node)
    builder.add_node("critique", critique_node)
    builder.add_edge(START, "draft")
    builder.add_edge("draft", "critique")
    builder.add_edge("critique", END)

    return builder.compile()
