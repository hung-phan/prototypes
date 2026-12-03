"""A terminal UI over the whole stack: DSPy -> AG-UI -> HTTP -> rendered widgets.

Why a UI at all, in a prototype otherwise made of tests: the two claims worth seeing
rather than asserting are that tokens arrive *progressively* and that an A2UI surface
becomes real widgets chosen by the client. Both are invisible in a passing test.

The HTTP hop is deliberate. AG-UI is a transport protocol, so talking to the endpoint
over a real socket exercises it; calling the module in-process would prove less. The
server runs in a thread on 127.0.0.1 with port 0 - the kernel picks a free port, so two
of these can run at once without colliding, and the bind stays on loopback because the
endpoint has no authentication.
"""

from __future__ import annotations

import asyncio
import socket
import threading
from typing import Any, ClassVar

import uvicorn
from textual import on, work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Footer, Header, Input, Label, RichLog, Rule, Static

from dspy_bedrock.server import build_app
from dspy_bedrock.ui.a2ui_render import Node, Surface, SurfaceError
from dspy_bedrock.ui.agui_client import Event, stream_run

LOOPBACK = "127.0.0.1"

DEFAULT_NOTE = (
    "Customers in the EU report the checkout page spins forever after they press pay. "
    "Started about 20 minutes ago. Card payments only."
)


class LoopbackServer:
    """uvicorn on a kernel-chosen loopback port, started in a daemon thread.

    The socket is opened here rather than by uvicorn so the port is known before the
    server thread starts; otherwise the client would have to poll for it.
    """

    def __init__(self) -> None:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind((LOOPBACK, 0))
        self._socket.listen(16)
        self.port = self._socket.getsockname()[1]
        self._server = uvicorn.Server(
            uvicorn.Config(build_app(), log_level="warning", access_log=False)
        )
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def _serve(self) -> None:
        asyncio.run(self._server.serve(sockets=[self._socket]))

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.should_exit = True

    def url(self, path: str) -> str:
        return f"http://{LOOPBACK}:{self.port}{path}"


def node_widgets(node: Node, depth: int = 0) -> list[Any]:
    """Map resolved A2UI nodes onto Textual widgets.

    This is the client half of A2UI's security model: the mapping is a closed set, so a
    component the server invents cannot become behaviour here - it becomes a visible
    `unsupported` label instead.
    """
    if node.component == "Divider":
        return [Rule(line_style="dashed", classes="a2ui-divider")]

    if node.component == "Text":
        classes = "a2ui-caption" if node.variant == "caption" else "a2ui-text"

        return [Label(node.text, classes=classes)]

    if not node.supported:
        return [Label(f"<unsupported {node.component}>", classes="a2ui-unsupported")]

    children = [
        widget for child in node.children for widget in node_widgets(child, depth + 1)
    ]

    if node.component == "Row":
        return [Horizontal(*children, classes="a2ui-row")]

    if node.component == "Card":
        card = Vertical(*children, classes="a2ui-card")
        card.border_title = f"A2UI Card {node.id}"

        return [card]

    return [Vertical(*children, classes="a2ui-column")]


class StackApp(App):
    """Three panes: the streamed answer, the A2UI surface, the raw AG-UI event log."""

    CSS = """
    #panes { height: 1fr; }
    #left { width: 2fr; border: round $accent; padding: 0 1; }
    #right { width: 3fr; }
    #surface { border: round $success; padding: 0 1; height: 1fr; }
    #log { border: round $warning; padding: 0 1; height: 1fr; }
    #tokens { width: 100%; }
    .a2ui-card { border: round $accent; padding: 1 2; height: auto; width: 100%; }
    .a2ui-column, .a2ui-row { height: auto; width: 100%; }
    .a2ui-text { height: auto; width: 100%; }
    .a2ui-caption { color: $text-muted; height: auto; width: 100%; }
    .a2ui-unsupported { color: $error; height: auto; width: 100%; }
    .a2ui-divider { height: 1; margin: 0; }
    .pane-title { text-style: bold; }
    """

    BINDINGS: ClassVar = [("ctrl+c", "quit", "quit"), ("ctrl+r", "rerun", "rerun")]

    def __init__(self, note: str = DEFAULT_NOTE) -> None:
        super().__init__()
        self.note = note
        self.server = LoopbackServer()
        self.counter = 0

    def compose(self) -> ComposeResult:
        yield Header()
        yield Input(value=self.note, placeholder="describe an incident", id="note")

        with Horizontal(id="panes"):
            with VerticalScroll(id="left"):
                yield Label("streamed tokens", classes="pane-title")
                yield Static("", id="tokens")

            with Vertical(id="right"):
                with VerticalScroll(id="surface"):
                    yield Label("A2UI surface", classes="pane-title")

                yield RichLog(id="log", markup=True, max_lines=400)

        yield Footer()

    def on_mount(self) -> None:
        self.server.start()
        self.title = "dspy-bedrock"
        self.sub_title = self.server.url("/a2ui")
        self.run_triage(self.note)

    def on_unmount(self) -> None:
        self.server.stop()

    @on(Input.Submitted, "#note")
    def submitted(self, message: Input.Submitted) -> None:
        self.run_triage(message.value)

    def action_rerun(self) -> None:
        self.run_triage(self.query_one("#note", Input).value)

    @work(exclusive=True)
    async def run_triage(self, note: str) -> None:
        self.counter += 1
        log = self.query_one("#log", RichLog)
        tokens = self.query_one("#tokens", Static)
        surface_pane = self.query_one("#surface", VerticalScroll)

        await surface_pane.remove_children()
        await surface_pane.mount(Label("A2UI surface", classes="pane-title"))
        tokens.update("")
        log.clear()

        parts: dict[str, str] = {}

        try:
            async for event in stream_run(
                self.server.url("/a2ui"),
                note,
                thread_id=f"ui-{self.counter}",
                run_id=f"run-{self.counter}",
            ):
                log.write(f"[dim]{event.type}[/dim]")

                if event.type == "TEXT_MESSAGE_CONTENT":
                    key = str(event.get("messageId", ""))
                    parts[key] = parts.get(key, "") + str(event.get("delta", ""))
                    tokens.update("\n\n".join(parts.values()))

                elif event.type == "CUSTOM" and event.get("name") == "a2ui.surface":
                    await self.show_surface(event, surface_pane, log)

                elif event.type == "RUN_ERROR":
                    log.write(f"[red]RUN_ERROR {event.get('message')}[/red]")
        except Exception as error:
            log.write(f"[red]{type(error).__name__}: {error}[/red]")

    async def show_surface(
        self, event: Event, pane: VerticalScroll, log: RichLog
    ) -> None:
        try:
            surface = Surface.from_event_value(event.get("value", {}))
        except SurfaceError as error:
            log.write(f"[red]unrenderable surface: {error}[/red]")

            return

        log.write(f"[green]surface {surface.surface_id}[/green]")

        if surface.unsupported:
            log.write(f"[yellow]unsupported: {surface.unsupported}[/yellow]")

        for widget in node_widgets(surface.root):
            await pane.mount(widget)


def main() -> None:
    from dspy_bedrock.config import ConfigError, load
    from dspy_bedrock.lm import configure_litellm

    try:
        # cache=False or a repeated note replays from cache, which emits NO token
        # deltas at all and makes the streaming pane look broken
        configure_litellm(load(), cache=False)
    except ConfigError as error:
        raise SystemExit(str(error)) from error

    StackApp().run()


if __name__ == "__main__":
    main()
