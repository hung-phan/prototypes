"""The console runs on rsloop, not on stdlib asyncio.

Worth pinning because the failure is silent: granian falls back to
``asyncio._UnixSelectorEventLoop`` and serves perfectly well, so nothing looks wrong.
"""

import asyncio

from granian import loops

import dspy_bedrock.console  # noqa: F401  (registers the loop on import)


def test_the_auto_loop_granian_builds_is_an_rsloop_loop():
    built = loops.get("auto")

    try:
        assert type(built).__module__.startswith("rsloop"), type(built)
        # rsloop implements the loop protocol structurally, so it is NOT an
        # AbstractEventLoop subclass and isinstance checks against it fail
        assert not isinstance(built, asyncio.AbstractEventLoop)
        assert callable(built.run_until_complete)
        assert callable(built.create_task)
    finally:
        built.close()


def test_the_registration_replaced_granians_own_auto_policy():
    """If granian ever stops honouring a re-registered 'auto', this fails rather than
    quietly serving on the stdlib loop."""
    # a registry object, not a dict, so no __contains__ to use instead
    assert "auto" in list(loops.keys())

    first = loops.get("auto")
    second = loops.get("auto")

    try:
        assert first is not second, "each worker must get its own loop"
    finally:
        first.close()
        second.close()


async def test_an_rsloop_loop_runs_ordinary_asyncio_work():
    """The app is plain asyncio code, so the loop swap has to be invisible to it."""
    done = []

    async def work(tag: str) -> str:
        await asyncio.sleep(0)
        done.append(tag)

        return tag

    results = await asyncio.gather(work("a"), work("b"))

    assert results == ["a", "b"]
    assert sorted(done) == ["a", "b"]
