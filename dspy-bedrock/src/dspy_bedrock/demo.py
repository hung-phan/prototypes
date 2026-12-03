"""End-to-end demo: Bedrock -> DSPy 3.5 -> LangGraph -> AG-UI, streaming.

Runs the AG-UI endpoint in-process and drives it as a client, printing events as they
arrive, then runs the LangGraph two-node graph. Nothing listens on a port - the HTTP
call goes through an ASGI transport in this process, so there is no exposure.

Costs real Bedrock calls. Needs .env (see .env.example).
"""

import asyncio
import sys
import uuid

import httpx

from dspy_bedrock.config import ConfigError, load
from dspy_bedrock.graph import build_graph
from dspy_bedrock.lm import bedrock_lm, bedrock_lm_via_litellm, openai_bedrock_lm
from dspy_bedrock.server import build_app

QUESTION = "Why is a connection pool better than one connection per request?"


def _rule(title: str) -> None:
    print(f"\n{'=' * 72}\n{title}\n{'=' * 72}")


async def stream_through_agui(route: str) -> None:
    """Drive the AG-UI endpoint and render the event stream as it arrives."""
    _rule(f"AG-UI streaming over the {route} route")

    app = build_app()
    transport = httpx.ASGITransport(app=app)

    async with (
        httpx.AsyncClient(
            transport=transport, base_url="http://demo", timeout=120.0
        ) as client,
        client.stream(
            "POST",
            "/",
            json={
                "thread_id": str(uuid.uuid4()),
                "run_id": str(uuid.uuid4()),
                "messages": [{"id": "1", "role": "user", "content": QUESTION}],
                "tools": [],
                "context": [],
                "state": {},
            },
        ) as response,
    ):
        response.raise_for_status()

        async for line in response.aiter_lines():
            if not line.startswith("data: "):
                continue

            payload = line.removeprefix("data: ")

            # printed raw on purpose: the point is to show the actual wire events
            for marker in ("RUN_STARTED", "TEXT_MESSAGE_START", "STATE_SNAPSHOT"):
                if marker in payload:
                    print(f"  [{marker}]")

            if "TEXT_MESSAGE_CONTENT" in payload:
                import json

                print(json.loads(payload)["delta"], end="", flush=True)

            if "RUN_FINISHED" in payload:
                print("\n  [RUN_FINISHED]")
            if "RUN_ERROR" in payload:
                print(f"\n  [RUN_ERROR] {payload}")


async def run_graph() -> None:
    _rule("LangGraph: two async DSPy nodes")

    graph = build_graph()
    result = await graph.ainvoke({"question": QUESTION})

    print(f"answer : {result.get('answer')}")
    print(f"verdict: {result.get('verdict')}")


async def main() -> int:
    try:
        settings = load()
    except ConfigError as error:
        print(f"Cannot run: {error}")

        return 1

    print(f"profile={settings.profile} region={settings.region}")
    print(f"model={settings.model_id}")

    import dspy

    adapter = dspy.ChatAdapter(use_json_adapter_fallback=False)

    # the recommended route: no custom code, every Bedrock model, streams
    try:
        primary, label = bedrock_lm_via_litellm(settings), "litellm compatibility"
    except RuntimeError:
        primary, label = bedrock_lm(settings), "boto3 Converse (no litellm installed)"

    with dspy.context(lm=primary, adapter=adapter):
        await stream_through_agui(label)
        await run_graph()

    # the litellm-free alternative, to show the same architecture over a custom engine
    if label.startswith("litellm"):
        with dspy.context(lm=bedrock_lm(settings), adapter=adapter):
            await stream_through_agui("boto3 Converse engine")

    # Route C: the native OpenAI provider over SigV4, if the model is served there
    if settings.model_id.startswith("openai."):
        native = openai_bedrock_lm(settings)

        with dspy.context(
            lm=native, adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)
        ):
            await stream_through_agui("native OpenAIChatLM + SigV4")
    else:
        _rule("Skipping the native OpenAI route")
        print(
            f"{settings.model_id} is not an openai.* model, so it is not served on\n"
            "/openai/v1. Set BEDROCK_MODEL_ID to e.g. openai.gpt-oss-120b-1:0 to try it."
        )

    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
