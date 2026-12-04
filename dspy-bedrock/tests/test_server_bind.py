"""The AG-UI server's bind guard and question extraction.

The bind guard is the only thing standing between an unauthenticated endpoint and the
network, so its branches are covered individually rather than by one happy-path test.
tests/test_streaming_agui.py already covers the SSE endpoint and the plain
loopback/non-loopback decision; these are the branches it does not reach.
"""

import pytest
from ag_ui.core import AssistantMessage, RunAgentInput, TextPart, UserMessage

from dspy_bedrock import server
from dspy_bedrock.server import _is_loopback, _question_from, serve


def run_input(messages) -> RunAgentInput:
    return RunAgentInput(thread_id="t", run_id="r", messages=messages)


def user(content, index: int = 0) -> UserMessage:
    return UserMessage(id=f"u{index}", role="user", content=content)


@pytest.mark.parametrize(
    "host",
    [
        "evil.example.com",
        "example.com",
        "not-an-ip",
        "",
        "127.0.0.1.evil.com",
    ],
)
def test_a_hostname_is_never_treated_as_loopback(host):
    """ip_address() raises on a name, and the except branch must answer False. Were it
    to answer True, any resolvable name would open the endpoint to the network."""
    assert _is_loopback(host) is False


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "::1", "localhost"])
def test_loopback_forms_are_recognised(host):
    assert _is_loopback(host) is True


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "10.0.0.5", "192.168.1.9"])  # noqa: S104
def test_serve_refuses_every_routable_bind(host):
    with pytest.raises(ValueError, match="no authentication"):
        serve(host=host)


def test_serve_refuses_before_importing_or_configuring_anything(monkeypatch):
    started = []
    monkeypatch.setattr(server, "build_app", lambda *a, **k: started.append("build_app"))

    with pytest.raises(ValueError, match="refusing to bind"):
        serve(host="0.0.0.0")  # noqa: S104

    assert started == []


def test_serve_starts_granian_on_an_accepted_host(monkeypatch):
    """serve() must hand granian the loopback address it was given, and no app object:
    workers are spawned, so the app is named and built in the worker."""
    built = {}

    class FakeGranian:
        def __init__(self, target, **options):
            built.update(target=target, **options)

        def serve(self):
            built["served"] = True

    monkeypatch.setattr("granian.Granian", FakeGranian)
    # a machine with a .env must not let this pass by configuring a real LM
    for key in ("AWS_PROFILE", "AWS_REGION"):
        monkeypatch.delenv(key, raising=False)

    serve(host="127.0.0.1", port=9999)

    assert built["address"] == "127.0.0.1"
    assert built["port"] == 9999
    assert built["target"] == "dspy_bedrock.asgi:app"
    assert built["interface"] == "asgi"
    assert built["factory"] is True
    assert built["served"] is True


def test_serve_does_not_build_the_app_in_the_parent(monkeypatch):
    """Granian spawns workers, so an app built here would be thrown away - and
    configuring the LM here would leave the worker's own import unconfigured."""
    touched = []
    monkeypatch.setattr(server, "build_app", lambda *a, **k: touched.append("build_app"))
    monkeypatch.setattr(
        "dspy_bedrock.lm.configure_litellm", lambda **_: touched.append("configure")
    )
    monkeypatch.setattr(
        "granian.Granian", lambda *a, **k: type("S", (), {"serve": lambda s: None})()
    )

    serve(host="127.0.0.1", port=9999)

    assert touched == []


def test_the_last_user_message_wins():
    messages = [
        user("first", 1),
        AssistantMessage(id="a1", role="assistant", content="ignored"),
        user("second", 2),
    ]

    assert _question_from(run_input(messages)) == "second"


@pytest.mark.parametrize(
    "messages",
    [
        [],
        [AssistantMessage(id="a1", role="assistant", content="only an assistant turn")],
        [user("")],
        [user("   ")],
        # multimodal content is a list of parts, so isinstance(str) declines it
        [user([TextPart(type="text", text="a picture followed")])],
    ],
)
def test_an_unusable_message_list_falls_back_instead_of_raising(messages):
    """A client may legitimately open a run with no usable user turn; the endpoint
    must still produce a prompt rather than 500."""
    assert _question_from(run_input(messages)) == "What should I ask you?"


def test_an_object_with_no_role_is_skipped_rather_than_crashing():
    """_question_from reads role and content with getattr defaults; AG-UI message
    unions change between SDK versions, so an unrecognised entry must not raise."""
    run = run_input([user("kept")])
    object.__setattr__(run, "messages", [object(), *run.messages])

    assert _question_from(run) == "kept"


def test_the_worker_factory_configures_the_lm_itself(monkeypatch):
    """asgi.app runs in the spawned worker, where nothing serve() did survives, so it
    has to configure the LM on its own rather than inherit it."""
    from dspy_bedrock import asgi

    configured = []
    # asgi binds the name at import, so the patch target is asgi's own reference
    monkeypatch.setattr(asgi, "configure_litellm", lambda **k: configured.append(k))

    built = asgi.app()

    assert configured == [{"cache": False}], "the worker must disable the LM cache"
    assert built.routes, "no routes on the built app"
