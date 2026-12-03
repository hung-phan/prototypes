"""The model-composed surface: the mapping, the gates, and what the union refuses."""

import json
from types import SimpleNamespace

import dspy
import pytest
from pydantic import TypeAdapter, ValidationError

from dspy_bedrock.a2ui_render import RENDERABLE, Surface
from dspy_bedrock.compose import (
    MAX_BLOCKS,
    Act,
    Actions,
    Block,
    Callout,
    Checklist,
    Choices,
    Clip,
    Composer,
    Drawer,
    Evidence,
    Fact,
    Facts,
    Gauge,
    Heading,
    Link,
    Note,
    Option,
    Panel,
    Panels,
    Prose,
    Reply,
    Split,
    Step,
    When,
    block_fragment,
    blocks_to_surface,
    complete_objects,
    gallery_surface,
    plain,
    safe_media_url,
    safe_url,
    stream_fragments,
)

BLOCKS = TypeAdapter(Block)


def components(tree) -> list[dict]:
    return json.loads(tree.to_json())


def kinds(tree) -> set[str]:
    return {entry["component"] for entry in components(tree)}


def surface_of(*blocks, severity: str = "high", source: str = "cloudwatch"):
    return blocks_to_surface(
        SimpleNamespace(blocks=list(blocks), severity=severity, source=source)
    )


def first(tree, component: str) -> dict:
    return next(e for e in components(tree) if e["component"] == component)


def texts(tree) -> list[str]:
    return [e["text"] for e in components(tree) if e["component"] == "Text"]


# --------------------------------------------------------------- the mapping


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        (Heading(text="h"), "Text"),
        (Prose(text="p"), "Text"),
        (Note(text="n"), "Text"),
        (Callout(icon="warning", text="c"), "Icon"),
        (Facts(rows=[Fact(label="a", value="b")]), "List"),
        (Gauge(label="g", value=5), "Slider"),
        (Checklist(steps=[Step(label="s")]), "CheckBox"),
        (Choices(label="c", options=[Option(label="o", value="o")]), "ChoicePicker"),
        (Reply(label="r"), "TextField"),
        (When(label="w"), "DateTimeInput"),
        (Actions(acts=[Act(label="a")]), "Button"),
        (Link(label="l", url="https://ok.example/x"), "Button"),
        (Panels(panels=[Panel(title="t", body="b")]), "Tabs"),
        (Evidence(caption="c", url="/sample/metric.png"), "Image"),
        (Clip(media="video", url="/sample/a.mp4"), "Video"),
        (Clip(media="audio", url="/sample/note.wav"), "AudioPlayer"),
        (Drawer(label="d"), "Modal"),
        (Split(), "Divider"),
    ],
)
def test_each_block_kind_becomes_its_component(block, expected):
    assert expected in kinds(surface_of(block))


@pytest.mark.parametrize(
    "block",
    [
        Facts(rows=[]),
        Checklist(steps=[]),
        Choices(label="c", options=[]),
        Actions(acts=[]),
        Panels(panels=[]),
    ],
)
def test_a_block_with_nothing_in_it_contributes_no_component(block):
    """An empty container would draw as an empty box, which reads as a bug."""
    assert kinds(surface_of(block)) == {"Card", "Column", "Text", "Divider"}


def test_a_surface_with_no_blocks_says_so_rather_than_drawing_an_empty_card():
    assert "the model returned no blocks" in " ".join(texts(surface_of()))


def test_blocks_past_the_cap_are_dropped():
    tree = surface_of(*[Prose(text=f"p{n}") for n in range(MAX_BLOCKS + 6)])

    assert len([t for t in texts(tree) if t.startswith("p")]) == MAX_BLOCKS


def test_the_severity_and_source_header_is_omitted_when_there_is_neither():
    assert "high" not in " ".join(
        texts(surface_of(Prose(text="p"), severity="", source=""))
    )


def test_an_unknown_severity_is_dropped_rather_than_shown():
    """The model is asked for an enum; the mapping does not trust it to honour one."""
    header = texts(surface_of(Prose(text="p"), severity="catastrophic", source="cw"))[0]

    assert header == "cw"


def test_a_gauge_outside_zero_to_a_hundred_is_clamped_into_the_track():
    assert first(surface_of(Gauge(label="g", value=250)), "Slider")["value"] == 100
    assert first(surface_of(Gauge(label="g", value=-9)), "Slider")["value"] == 0


def test_a_chosen_value_the_model_did_not_offer_is_dropped():
    """Otherwise a ChoicePicker arrives pre-selected on a value it cannot display."""
    picked = first(
        surface_of(
            Choices(
                label="region",
                options=[Option(label="eu", value="euw1")],
                chosen=["euw1", "not-an-option"],
            )
        ),
        "ChoicePicker",
    )

    assert picked["value"] == ["euw1"]


def test_a_heading_carries_its_role_as_an_a2ui_extension_not_a_new_component():
    """A2UI's basic Text has only caption/body, so hierarchy rides in `@metadata`."""
    heading = first(surface_of(Heading(text="title"), severity="", source=""), "Text")

    assert heading["text"] == "title"
    assert heading["@metadata"]["extensions"]["role"] == "heading"


# ------------------------------------------------------------------ the gates


@pytest.mark.parametrize(
    ("url", "kept"),
    [
        ("https://ok.example/a", True),
        ("http://ok.example/a", True),
        ("/sample/metric.png", True),
        ("javascript:alert(1)", False),
        ("data:text/html,<script>x</script>", False),
        ("//evil.example/a", False),
        ("ftp://h/x", False),
        ("", False),
        ("   ", False),
        ("sample/relative.png", False),
        # urlparse raises on this rather than returning something to inspect
        ("http://[", False),
    ],
)
def test_only_http_s_or_a_same_origin_path_survives_as_a_link(url, kept):
    assert bool(safe_url(url)) is kept


@pytest.mark.parametrize(
    "url", ["https://ok.example/a.png", "http://evil.example/pixel.gif"]
)
def test_media_on_another_host_is_dropped_even_though_the_scheme_is_fine(url):
    """An <img src> is fetched on sight, so an absolute URL is a tracking pixel: the
    host learns the operator opened this surface. A link is different - it waits for a
    click - so `safe_url` keeps the same value `safe_media_url` refuses."""
    assert safe_url(url)
    assert safe_media_url(url) == ""


def test_a_link_the_gate_rejects_degrades_to_text_rather_than_a_dead_button():
    tree = surface_of(Link(label="Runbook", url="javascript:alert(1)"))

    assert "Button" not in kinds(tree)
    assert any("link withheld" in text for text in texts(tree))


@pytest.mark.parametrize(
    "block",
    [
        Evidence(caption="c", url="http://evil.example/pixel.gif"),
        Clip(media="video", caption="c", url="http://evil.example/v.mp4"),
        Clip(media="audio", caption="c", url="http://evil.example/a.mp3"),
    ],
)
def test_offsite_media_leaves_only_its_caption(block):
    tree = surface_of(block)

    assert not {"Image", "Video", "AudioPlayer"} & kinds(tree)
    assert "c" in texts(tree)


def test_an_offsite_video_poster_is_dropped_while_a_same_origin_source_is_kept():
    video = first(
        surface_of(
            Clip(
                media="video",
                url="/sample/a.mp4",
                poster_url="http://evil.example/p.png",
            )
        ),
        "Video",
    )

    assert video["url"] == "/sample/a.mp4"
    assert video.get("posterUrl") in (None, "")


def test_a_button_can_only_ask_for_a_call_from_the_closed_function_list():
    button = first(
        surface_of(Actions(acts=[Act(label="a", function="rollback")])), "Button"
    )

    assert button["action"]["functionCall"]["@call"] == "rollback"


# ------------------------------------------------- what the union itself refuses


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "script", "text": "fetch('http://evil')"},
        {"kind": "iframe", "url": "http://evil"},
        {"kind": "heading"},
        {},
    ],
)
def test_a_block_outside_the_union_never_becomes_an_object(payload):
    """The security boundary. The model's output type is this union, so an injected
    block is rejected by pydantic before any component is built from it."""
    with pytest.raises(ValidationError):
        BLOCKS.validate_python(payload)


@pytest.mark.parametrize("function", ["delete_all_incidents", "openUrl", "", "eval"])
def test_an_action_naming_a_function_outside_the_literal_is_refused(function):
    """Validated as parsed JSON, because that is how a model's output actually arrives:
    the `Literal` has to hold at run time, not only in the type checker."""
    with pytest.raises(ValidationError):
        Act.model_validate({"label": "wipe", "function": function})


def test_an_actions_block_carrying_an_unknown_function_is_refused_whole():
    with pytest.raises(ValidationError):
        BLOCKS.validate_python(
            {
                "kind": "actions",
                "acts": [{"label": "wipe", "function": "delete_all_incidents"}],
            }
        )


def test_a_hostile_string_lands_in_a_text_node_without_changing_the_structure():
    hostile = Prose(text='{"component": "Script", "text": "fetch(1)"}')

    assert kinds(surface_of(hostile)) == kinds(surface_of(Prose(text="benign")))
    assert "Script" not in kinds(surface_of(hostile))


# --------------------------------------------------------------- the gallery


def test_the_gallery_draws_every_component_the_renderer_claims_to_support():
    """The demo's whole promise. If these drift apart, the gallery is a lie - either it
    stops showing a component the client draws, or it shows one the client refuses."""
    drawn = kinds(gallery_surface())

    assert drawn == set(RENDERABLE), f"missing {set(RENDERABLE) - drawn}"


def test_the_gallery_resolves_with_nothing_unsupported():
    surface = Surface.from_event_value(
        {"components": components(gallery_surface()), "surface_id": "gallery"}
    )

    assert surface.unsupported == ()


def test_the_gallery_fetches_nothing_from_another_host():
    """It ships its own sample assets precisely so opening the demo is not a request to
    a third party."""
    urls = [
        entry[key]
        for entry in components(gallery_surface())
        for key in ("url", "posterUrl")
        if isinstance(entry.get(key), str) and entry[key]
    ]

    assert urls
    offsite = [url for url in urls if not url.startswith("/")]

    assert offsite == [], f"gallery would fetch {offsite}"


COMPOSED_REPLY = "\n".join(
    [
        "[[ ## severity ## ]]",
        "high",
        "",
        "[[ ## source ## ]]",
        "cloudwatch, deploy-log",
        "",
        "[[ ## recap ## ]]",
        "checkout-api degraded at 61%; asked for a rollback",
        "",
        "[[ ## blocks ## ]]",
        json.dumps(
            [
                {"kind": "heading", "text": "checkout-api degraded"},
                {"kind": "gauge", "label": "error rate", "value": 61},
                {
                    "kind": "actions",
                    "acts": [{"label": "Roll back", "function": "rollback"}],
                },
            ]
        ),
        "",
        "[[ ## completed ## ]]",
    ]
)


async def test_the_composer_parses_the_union_back_into_blocks():
    """Not just that a call returns: that DSPy's adapter round-trips the discriminated
    union into real Block objects rather than leaving dicts the mapping cannot match."""
    pytest.importorskip("litellm", reason="needs `uv sync --extra litellm`")

    lm = dspy.LM(
        "bedrock/amazon.nova-lite-v1:0",
        engine="litellm",
        aws_region_name="us-east-1",
        temperature=0,
        max_tokens=512,
        cache=False,
        mock_response=COMPOSED_REPLY,
    )

    with dspy.context(lm=lm, adapter=dspy.ChatAdapter(use_json_adapter_fallback=False)):
        prediction = await Composer().acall(request="what is wrong with checkout?")

    assert [block.kind for block in prediction.blocks] == [
        "heading",
        "gauge",
        "actions",
    ]
    assert prediction.blocks[2].acts[0].function == "rollback"
    assert {"Slider", "Button"} <= kinds(blocks_to_surface(prediction))


def test_the_gallery_claims_no_severity_because_it_is_not_an_incident():
    assert "static — no model ran" in texts(gallery_surface())[0]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("since **11:14 UTC**", "since 11:14 UTC"),
        ("the `/v2/charge` endpoint", "the /v2/charge endpoint"),
        ("__p99__ latency", "p99 latency"),
        ("**bold** and `code` and __under__", "bold and code and under"),
        ("spike to **94.7%**\nfrom **0.4%**", "spike to 94.7%\nfrom 0.4%"),
        # a lone marker is more often a glob or a footnote than emphasis
        ("match *.py files", "match *.py files"),
        ("2 * 3 = 6", "2 * 3 = 6"),
        ("a ** b", "a ** b"),
        ("", ""),
    ],
)
def test_markdown_emphasis_is_stripped_rather_than_rendered(raw, expected):
    """The renderer sets textContent, which is what keeps markup out of a surface - so
    `**bold**` arrives as literal asterisks. Stripping the markers keeps the words;
    interpreting them as HTML would reopen the hole textContent closes."""
    assert plain(raw) == expected


def test_a_composed_text_block_carries_no_emphasis_markers():
    tree = surface_of(Prose(text="`payment-gateway-eu` failed at **11:14 UTC**"))

    assert "payment-gateway-eu failed at 11:14 UTC" in texts(tree)


@pytest.mark.parametrize(
    ("block", "component", "field"),
    [
        (Checklist(steps=[Step(label="roll back `v2.14.1`")]), "CheckBox", "label"),
        (Reply(label="**notes**"), "TextField", "label"),
        (
            Choices(label="r", options=[Option(label="`eu-west-1`", value="e")]),
            "ChoicePicker",
            None,
        ),
    ],
)
def test_labels_that_bypass_the_text_helper_are_cleaned_too(block, component, field):
    """CheckBox, TextField and ChoicePicker carry their own label strings rather than
    wrapping a Text, so they would otherwise keep the markers."""
    entry = first(surface_of(block), component)
    rendered = entry[field] if field else " ".join(o["label"] for o in entry["options"])

    assert "`" not in rendered
    assert "**" not in rendered


# -------------------------------------------------- progressive rendering


@pytest.mark.parametrize("slice_size", [1, 3, 7, 50, 10_000])
def test_objects_are_found_whatever_size_the_chunks_arrive_in(slice_size):
    """The scanner is fed a growing buffer, so it must not depend on where the chunk
    boundaries fall - a brace can arrive in a chunk of its own."""
    payload = json.dumps(
        [
            {"kind": "heading", "text": 'a } brace and a " quote'},
            {"kind": "gauge", "label": "err", "value": 61},
        ]
    )
    buffer = ""
    consumed = 0
    found: list[str] = []

    for start in range(0, len(payload), slice_size):
        buffer += payload[start : start + slice_size]
        objects, consumed = complete_objects(buffer, consumed)
        found += objects

    assert [json.loads(o)["kind"] for o in found] == ["heading", "gauge"]


@pytest.mark.parametrize(
    ("text", "kinds"),
    [
        # a backslash-escaped quote must not end the string early
        (r'[{"kind": "prose", "text": "a \" quote"}]', ["prose"]),
        # an escaped backslash before a quote DOES end it
        (r'[{"kind": "prose", "text": "back\\\\"}]', ["prose"]),
        (r'[{"kind": "prose", "text": "braces {} inside"}]', ["prose"]),
        ("[]", []),
        ("", []),
        # an object still arriving yields nothing yet
        ('[{"kind": "prose", "text": "half', []),
    ],
)
def test_strings_cannot_close_an_object_early(text, kinds):
    objects, _ = complete_objects(text)

    assert [json.loads(o)["kind"] for o in objects] == kinds


def test_the_scanner_resumes_from_the_offset_it_returned():
    """Otherwise every poll re-emits every block it has already seen."""
    first = '[{"kind": "note", "text": "one"}'
    objects, consumed = complete_objects(first)

    assert len(objects) == 1

    whole = first + ', {"kind": "note", "text": "two"}]'
    more, _ = complete_objects(whole, consumed)

    assert [json.loads(o)["text"] for o in more] == ["two"]


def fragment_of(block, index: int) -> tuple[list[dict], str]:
    """block_fragment returns None for a block that maps to nothing; these do not."""
    fragment = block_fragment(block, index)

    assert fragment is not None, f"{block.kind} produced no fragment"

    return fragment


@pytest.mark.parametrize(
    ("block", "expected_root"),
    [
        (Heading(text="h"), "b4"),
        (Panels(panels=[Panel(title="t", body="b")]), "b4"),
        (Drawer(label="d", body="x"), "b4"),
    ],
)
def test_a_fragment_is_rooted_on_its_own_prefixed_id(block, expected_root):
    components, root = fragment_of(block, 4)
    ids = {entry["id"] for entry in components}

    assert root == expected_root
    assert root in ids
    assert all(i.startswith("b4") for i in ids), ids


def test_every_reference_shape_is_reprefixed_not_just_children():
    """Modal uses trigger/content and Tabs uses tabs[].child. A reference left pointing
    at the old `root__` id is a dangling ref the client refuses."""
    components, root = fragment_of(
        Drawer(label="open", title="t", body="b", rows=[Fact(label="k", value="v")]), 2
    )
    by_id = {entry["id"]: entry for entry in components}
    modal = by_id[root]

    assert modal["component"] == "Modal"

    for key in ("trigger", "content"):
        assert modal[key] in by_id, f"{key} dangles"

    tabs = fragment_of(Panels(panels=[Panel(title="t", body="b")]), 3)[0]
    tab_entry = next(e for e in tabs if e["component"] == "Tabs")

    assert all(tab["child"].startswith("b3") for tab in tab_entry["tabs"])


def test_a_block_that_maps_to_nothing_produces_no_fragment():
    """An empty container would otherwise arrive as an empty box."""
    assert block_fragment(Facts(rows=[]), 0) is None


async def streamed(*items):
    for item in items:
        yield item


def response(field: str, chunk: str):
    return SimpleNamespace(signature_field_name=field, chunk=chunk)


async def collect(*items) -> list[tuple[str, dict]]:
    return [pair async for pair in stream_fragments(streamed(*items))]


async def test_fragments_are_emitted_as_each_block_closes():
    blocks = json.dumps([{"kind": "heading", "text": "h"}, {"kind": "note", "text": "n"}])
    out = await collect(
        response("severity", "high"),
        response("source", "cloudwatch"),
        *[response("blocks", c) for c in (blocks[:20], blocks[20:])],
        dspy.Prediction(
            severity="high",
            source="cloudwatch",
            recap="r",
            blocks=[Heading(text="h"), Note(text="n")],
        ),
    )
    kinds = [kind for kind, _ in out]

    assert kinds == ["open", "block", "block", "snapshot", "close"]
    assert out[0][1]["header"] == "high · cloudwatch"
    assert [p["kind"] for k, p in out if k == "block"] == ["heading", "note"]


async def test_a_field_we_do_not_stream_is_ignored():
    """Only severity, source and blocks are listened for; another field must not be
    concatenated into one of them."""
    out = await collect(
        response("recap", "ignored"),
        response("severity", "low"),
        response("source", "cw"),
        response("blocks", '[{"kind": "note", "text": "n"}]'),
    )

    assert [kind for kind, _ in out] == ["open", "block", "close"]
    assert out[0][1]["header"] == "low · cw"


async def test_a_block_that_maps_to_nothing_is_skipped_mid_stream():
    out = await collect(
        response(
            "blocks", '[{"kind": "facts", "rows": []}, {"kind": "note", "text": "n"}]'
        )
    )

    assert [p["kind"] for k, p in out if k == "block"] == ["note"]
    assert out[-1][1]["blocks"] == 1


async def test_an_unknown_severity_does_not_reach_the_header():
    out = await collect(
        response("severity", "catastrophic"),
        response("source", "cw"),
        response("blocks", '[{"kind": "note", "text": "n"}]'),
    )

    assert out[0][1]["header"] == "cw"


async def test_a_header_with_neither_part_is_empty_rather_than_a_separator():
    out = await collect(response("blocks", '[{"kind": "note", "text": "n"}]'))

    assert out[0][1]["header"] == ""


async def test_a_run_with_no_blocks_at_all_still_opens_and_closes():
    out = await collect(response("severity", "low"), response("source", "cw"))

    assert [kind for kind, _ in out] == ["open", "close"]
    assert out[-1][1] == {"blocks": 0, "refused": []}


def test_an_entry_without_an_id_is_passed_through_untouched():
    """The builder always sets ids, so this only guards against a hand-made list - but
    renaming `None` would crash rather than degrade."""
    from dspy_bedrock.compose import _reprefix

    out = _reprefix(
        [{"component": "Text", "text": "x"}, {"id": "root", "child": "root__a"}], "b9"
    )

    assert out[0] == {"component": "Text", "text": "x"}
    assert out[1] == {"id": "b9", "child": "b9__a"}


async def test_the_tolerated_stream_stops_after_reporting_a_failure():
    """A consumer that keeps iterating past the failure must not get the same error
    forever, or a broken stream becomes an infinite one."""
    from dspy_bedrock.compose import _Failure, _tolerated

    async def breaks():
        yield "first"
        raise RuntimeError("mid-stream")

    seen = [item async for item in _tolerated(breaks())]

    assert seen[0] == "first"
    assert isinstance(seen[1], _Failure)
    assert str(seen[1].error) == "mid-stream"
    assert len(seen) == 2


async def test_a_clean_stream_ends_without_a_failure_item():
    from dspy_bedrock.compose import _tolerated

    async def fine():
        yield 1
        yield 2

    assert [item async for item in _tolerated(fine())] == [1, 2]
