"""A small LangGraph graph with DSPy modules inside it.

DSPy lives inside node closures rather than as a
LangGraph node class, the graph is fully async, and nodes get a writer to push
streaming events out through LangGraph's ``custom`` channel.

``custom`` rather than ``astream_events`` on purpose: these nodes call DSPy directly
instead of being LangChain Runnables, so ``astream_events``' automatic ``on_llm_stream``
callbacks would never fire.
"""

from typing import Annotated, Any

import dspy
from langgraph.graph import END, START, StateGraph
from typing_extensions import TypedDict


class Draft(dspy.Signature):
    """Answer the question, then critique your own answer."""

    question: str = dspy.InputField()
    answer: str = dspy.OutputField(desc="a direct answer, two sentences at most")


class Critique(dspy.Signature):
    """Judge an answer and say what is missing."""

    question: str = dspy.InputField()
    answer: str = dspy.InputField()
    verdict: str = dspy.OutputField(desc="one sentence: is the answer adequate, and why")


class DraftModule(dspy.Module):
    def __init__(self) -> None:
        super().__init__()
        self.predict = dspy.Predict(Draft)

    async def aforward(self, question: str) -> dspy.Prediction:
        return await self.predict.acall(question=question)


class CritiqueModule(dspy.Module):
    def __init__(self) -> None:
        super().__init__()
        self.predict = dspy.Predict(Critique)

    async def aforward(self, question: str, answer: str) -> dspy.Prediction:
        return await self.predict.acall(question=question, answer=answer)


def _last_write(current: Any, incoming: Any) -> Any:
    return incoming if incoming is not None else current


class ReviewState(TypedDict):
    question: str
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
        prediction = await draft.acall(question=state["question"])

        return {"answer": prediction.answer}

    async def critique_node(state: ReviewState) -> dict[str, Any]:
        prediction = await critique.acall(
            question=state["question"], answer=state["answer"]
        )

        return {"verdict": prediction.verdict}

    # ty does not see a plain TypedDict as satisfying langgraph's TypedDictLikeV1/V2
    # structural bounds; the graph compiles and runs, and the tests cover it
    builder = StateGraph(ReviewState)  # ty: ignore[invalid-argument-type]
    builder.add_node("draft", draft_node)
    builder.add_node("critique", critique_node)
    builder.add_edge(START, "draft")
    builder.add_edge("draft", "critique")
    builder.add_edge("critique", END)

    return builder.compile()
