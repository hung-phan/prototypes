"""The ASGI app granian imports, once per worker.

Granian *spawns* its workers rather than forking, so a worker re-imports this module
and nothing configured in the parent process survives into it. Anything the app needs
set up therefore belongs here rather than in ``serve``.
"""

from fastapi import FastAPI

from dspy_bedrock.lm import configure_litellm
from dspy_bedrock.server import build_app


def app() -> FastAPI:
    # cache=False or a repeated note replays from cache, which emits no token deltas at
    # all and leaves the console's record pane empty with nothing actually wrong
    configure_litellm(cache=False)

    return build_app()
