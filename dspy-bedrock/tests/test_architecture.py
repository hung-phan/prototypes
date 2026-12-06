"""The explainer's facts, and the two places the server and the client must agree.

A page describing a system is the thing most likely to rot, so ``describe()`` reads the
real objects rather than restating them. These tests pin that, and then go one further:
the Python half and the JavaScript half of the security model are separate literals in
separate languages, and nothing but a test stops them drifting apart.
"""

import json
import re
from pathlib import Path

import pytest

from dspy_bedrock.a2ui_render import RENDERABLE
from dspy_bedrock.architecture import CONTAINERS, INPUTS, MEDIA, _block_kinds, describe
from dspy_bedrock.compose import (
    FUNCTIONS,
    MAX_BLOCKS,
    ROLES,
    SEVERITIES,
    STREAMED_FIELDS,
    _block_to_component,
)
from dspy_bedrock.config import COMPOSE_MAX_TOKENS, MODEL_ID, SUB_MODEL_ID

WEB = Path(__file__).resolve().parents[1] / "src" / "dspy_bedrock" / "web"
FACTS = describe()


def js_set(source: str, name: str) -> set[str]:
    """Pull a `const NAME = new Set([...])` literal out of the client."""
    match = re.search(rf"const {name} = new Set\(\[(.*?)\]\)", source, re.DOTALL)

    assert match, f"{name} is not a Set literal in app.js any more"

    return set(re.findall(r'"([^"]+)"', match.group(1)))


@pytest.fixture(scope="module")
def client_source() -> str:
    return (WEB / "app.js").read_text()


# ------------------------------------- the two halves of the security model


def test_the_client_draws_exactly_what_the_server_will_validate(client_source):
    """RENDERABLE exists twice, once per language. If the Python set grows and the
    JavaScript one does not, the server cheerfully validates a surface the client then
    refuses - and the refusal looks like a bug in the model."""
    assert js_set(client_source, "RENDERABLE") == set(RENDERABLE)


def test_every_action_the_server_can_ask_for_has_a_client_handler(client_source):
    """A Literal the client does not know about renders struck through and disabled, so
    a legitimate button would look like a neutralised one."""
    handled = js_set(client_source, "HANDLED")

    assert set(FUNCTIONS) <= handled, set(FUNCTIONS) - handled


def test_the_client_handles_nothing_the_server_cannot_ask_for(client_source):
    """The other direction. open_modal is the client's own, since opening a panel the
    surface already sent reveals nothing new."""
    handled = js_set(client_source, "HANDLED")

    assert handled - set(FUNCTIONS) == {"open_modal"}


# -------------------------------------------------- the facts the page renders


def test_the_catalog_count_is_the_renderable_set():
    assert FACTS["catalog"]["total"] == len(RENDERABLE)


def test_the_catalog_groups_partition_the_whole_set():
    """Grouping is only for reading, but a component in no group would be invisible on
    the page while still being drawable."""
    grouped = (
        FACTS["catalog"]["containers"]
        + FACTS["catalog"]["inputs"]
        + FACTS["catalog"]["media"]
        + FACTS["catalog"]["other"]
    )

    assert sorted(grouped) == sorted(RENDERABLE)
    assert len(grouped) == len(set(grouped)), "a component is in two groups"


@pytest.mark.parametrize("group", [CONTAINERS, INPUTS, MEDIA])
def test_no_group_names_a_component_the_renderer_does_not_draw(group):
    assert set(group) <= set(RENDERABLE), set(group) - set(RENDERABLE)


def test_the_block_kinds_are_the_union_members_in_declaration_order():
    assert FACTS["blocks"]["kinds"] == _block_kinds()
    assert FACTS["blocks"]["total"] == len(_block_kinds())


def test_every_block_kind_the_page_lists_actually_maps_to_something():
    """The page says the model may choose these. A kind with no mapping would be offered
    and then silently dropped."""
    import inspect

    source = inspect.getsource(_block_to_component)
    missing = [kind for kind in _block_kinds() if f'"{kind}"' not in repr(source)]

    # the match is on the class, not the literal, so check the class names instead
    cased = [
        kind for kind in _block_kinds() if kind.title().replace("_", "") not in source
    ]

    assert not missing or not cased, f"unmapped kinds: {cased}"


def test_the_action_names_are_the_closed_function_list():
    assert FACTS["actions"]["names"] == list(FUNCTIONS)
    assert FACTS["actions"]["total"] == len(FUNCTIONS)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (("models", "main"), MODEL_ID),
        (("models", "sub"), SUB_MODEL_ID),
        (("models", "compose_max_tokens"), COMPOSE_MAX_TOKENS),
        (("blocks", "cap"), MAX_BLOCKS),
    ],
)
def test_the_page_reports_the_configured_value_not_a_copy_of_it(path, expected):
    value = FACTS

    for key in path:
        value = value[key]

    assert value == expected


def test_the_severities_and_roles_come_from_the_code():
    assert FACTS["severities"] == list(SEVERITIES)
    assert FACTS["blocks"]["roles"] == list(ROLES)


def test_the_streamed_fields_are_the_ones_the_compose_route_asks_for():
    assert FACTS["streamed_fields"] == [field for _, field in STREAMED_FIELDS]


def test_every_route_the_page_lists_exists_on_the_app():
    """Otherwise the page documents a route a reader cannot reach."""
    from dspy_bedrock.server import build_app

    served = {
        f"{method} {route.path}"
        for route in build_app().routes
        for method in getattr(route, "methods", set())
        if hasattr(route, "path")
    }

    for route in FACTS["routes"]:
        assert route["path"] in served, f"{route['path']} is documented but not served"


def test_every_documented_route_says_whether_it_streams():
    for route in FACTS["routes"]:
        assert route["streams"]
        assert route["translation"]
        assert route["demo"]
        assert route["shows"]


def test_the_whole_payload_is_json_serialisable():
    """It is delivered as JSON, so a set or a dataclass in there is a 500."""
    assert json.loads(json.dumps(FACTS)) == FACTS


# --------------------------------------------------------------- the endpoint


async def test_the_architecture_endpoint_serves_the_same_facts():
    import httpx

    from dspy_bedrock.server import build_app

    transport = httpx.ASGITransport(build_app())

    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver", timeout=10
    ) as client:
        response = await client.get("/architecture")

    assert response.status_code == 200

    served = response.json()

    # runtime.loop is read from the loop actually running, so it differs between a
    # request and the module-level FACTS captured without one; everything else must match
    assert served["runtime"]["loop"] == "asyncio"
    assert served.pop("runtime")["server"] == FACTS["runtime"]["server"]
    assert served == {k: v for k, v in FACTS.items() if k != "runtime"}


def test_the_explainer_script_is_served_beside_the_page():
    assert (WEB / "explain.js").is_file()
    assert "explain.js" in (WEB / "index.html").read_text()


def test_the_explainer_reads_its_facts_rather_than_hardcoding_a_count():
    """The whole point. A literal 18 in the page is a lie waiting to happen."""
    source = (WEB / "explain.js").read_text()

    assert 'fetch("architecture")' in source

    for number in (str(len(RENDERABLE)), str(len(FUNCTIONS)), str(len(_block_kinds()))):
        assert f"({number})" not in source
        assert f"'{number}'" not in source

    # a spelled-out count drifts exactly as silently as a numeral, and the numeral
    # check missed one for three pull requests
    for word in ("five", "six", "seven", "eight", "nine", "ten"):
        assert f"The {word} " not in source, f"hardcoded count: {word}"


def test_the_runtime_facts_name_granian():
    facts = describe()["runtime"]

    assert facts["server"].startswith("granian ")
    assert facts["loop"] == "none running", "no loop in a sync test"


async def test_the_runtime_loop_is_read_from_the_running_loop():
    """It reports the loop actually running, so the page cannot claim rsloop while
    serving on something else - which is exactly how this went wrong twice."""
    assert describe()["runtime"]["loop"] == "asyncio"
