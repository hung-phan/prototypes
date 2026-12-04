"""``python -m dspy_bedrock.console`` - the console.

Two measured constraints decide the shape of this file.

Granian resolves the event loop inside its worker *before* it imports the ASGI
target, so registering the loop in ``asgi.py`` is too late - the worker then serves on
``asyncio._UnixSelectorEventLoop``. It has to happen at import of the worker's main
module instead.

That main module cannot be ``__main__.py``. Granian spawns its workers, and
``multiprocessing.spawn._fixup_main_from_name`` returns early for any name equal to or
ending in ``__main__``, so a package's ``__main__.py`` is never re-imported in the
child and the registration never runs there. Any other module name is re-run as
``__mp_main__``. Hence ``console.py``, and hence no ``python -m dspy_bedrock``.
"""

import rsloop
from granian import loops

from dspy_bedrock.server import serve


@loops.register("auto")
def _build_loop():
    return rsloop.new_event_loop()


if __name__ == "__main__":
    serve()
