"""The async engine offloads a blocking boto3 call with asyncio.to_thread, so whether
it delivers REAL concurrency or just an async-looking facade is worth pinning.

Concurrency is asserted as observed overlap, never as elapsed time: a wall-clock
threshold would flake under pytest-xdist on a loaded machine.
"""

import asyncio
import threading
import time

import dspy
import pytest

from dspy_bedrock.engine import AsyncBedrockConverseEngine, BedrockConverseEngine

REPLY_TEXT = "[[ ## answer ## ]]\nParis\n\n[[ ## completed ## ]]"


class OverlapCounter:
    """Records the peak number of converse calls in flight at once."""

    def __init__(self, hold: float = 0.05):
        self.hold = hold
        self.peak = 0
        self.total = 0
        self._in_flight = 0
        self._lock = threading.Lock()

    def converse(self, **_arguments):
        with self._lock:
            self._in_flight += 1
            self.total += 1
            self.peak = max(self.peak, self._in_flight)

        try:
            time.sleep(self.hold)
        finally:
            with self._lock:
                self._in_flight -= 1

        return {
            "output": {
                "message": {"role": "assistant", "content": [{"text": REPLY_TEXT}]}
            },
            "stopReason": "end_turn",
            "usage": {"inputTokens": 1, "outputTokens": 1, "totalTokens": 2},
            "ResponseMetadata": {"RequestId": "r"},
        }


def lm_over(fake) -> dspy.LM:
    return dspy.LM(
        "amazon.nova-lite-v1:0",
        engine=BedrockConverseEngine(client=fake),
        async_engine=AsyncBedrockConverseEngine(client=fake),
        temperature=0,
        max_tokens=16,
        cache=False,
    )


async def test_gathered_acalls_actually_overlap():
    fake = OverlapCounter()
    predict = dspy.Predict("question -> answer")

    with dspy.context(
        lm=lm_over(fake), adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)
    ):
        results = await asyncio.gather(
            *(predict.acall(question=f"q{index}") for index in range(5))
        )

    assert [result.answer for result in results] == ["Paris"] * 5
    assert fake.total == 5
    assert fake.peak > 1, f"calls ran one at a time (peak={fake.peak}): not real async"


async def test_a_single_acall_does_not_block_the_event_loop():
    fake = OverlapCounter(hold=0.1)
    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    with dspy.context(
        lm=lm_over(fake), adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)
    ):
        task = asyncio.create_task(ticker())
        await dspy.Predict("question -> answer").acall(question="q")
        task.cancel()

    assert ticks > 1, "the event loop was blocked for the whole provider call"


async def test_cancelling_the_await_does_not_abort_the_in_flight_request():
    """A documented limitation, not a bug: asyncio.to_thread cannot interrupt a
    blocking boto3 call, so cancelling frees the caller but still spends the tokens."""
    fake = OverlapCounter(hold=0.2)
    engine = AsyncBedrockConverseEngine(client=fake)
    request = dspy.lm15.Request(
        model="amazon.nova-lite-v1:0",
        messages=(dspy.lm15.Message(role="user", parts=(dspy.lm15.TextPart(text="x"),)),),
        system=None,
        tools=(),
        config=dspy.lm15.Config(max_tokens=16),
    )

    task = asyncio.create_task(engine.complete(request))
    await asyncio.sleep(0.05)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    await asyncio.sleep(0.3)

    assert fake.total == 1


def test_the_sync_engine_is_reused_across_parallel_dspy_threads():
    """dspy.Parallel drives the SYNC engine on its own threads, so one engine and one
    boto3 client must tolerate concurrent use."""
    fake = OverlapCounter()
    predict = dspy.Predict("question -> answer")

    with dspy.context(
        lm=lm_over(fake), adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)
    ):
        results = dspy.Parallel(num_threads=4)(
            [(predict, {"question": f"q{index}"}) for index in range(4)]
        )

    assert [result.answer for result in results] == ["Paris"] * 4
    assert fake.peak > 1, f"dspy.Parallel serialised the calls (peak={fake.peak})"
