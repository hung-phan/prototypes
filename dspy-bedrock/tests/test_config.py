"""Settings loading. These never touch AWS, and never read a real .env: load_dotenv is
neutralised and every key is set explicitly, so they behave identically on a developer
machine with a populated .env and on CI, which has none."""

import dataclasses

import pytest

from dspy_bedrock import config
from dspy_bedrock.config import (
    MODEL_ID,
    OPENAI_MODEL_ID,
    SUB_MODEL_ID,
    ConfigError,
    Settings,
    load,
)

REQUIRED = ("AWS_PROFILE", "AWS_REGION")
VALUES = {"AWS_PROFILE": "example-profile", "AWS_REGION": "us-east-1"}

# model ids used to come from here; a leftover one must not quietly take effect again
RETIRED = ("BEDROCK_MODEL_ID", "BEDROCK_SUB_MODEL_ID")


@pytest.fixture(autouse=True)
def hermetic_env(monkeypatch):
    """load() calls load_dotenv(), which reads whatever .env sits next to the project;
    a test that passes only because that file exists is a test of the machine."""
    monkeypatch.setattr(config, "load_dotenv", lambda *_, **__: None)

    for key in (*REQUIRED, *RETIRED):
        monkeypatch.delenv(key, raising=False)


def fill(monkeypatch, **changes: str | None) -> None:
    """Set the required keys, where None means leave that key unset."""
    for key, value in (VALUES | changes).items():
        if value is not None:
            monkeypatch.setenv(key, value)


@pytest.mark.parametrize("key", REQUIRED)
def test_a_missing_key_is_named_in_the_error(monkeypatch, key):
    fill(monkeypatch, **{key: None})

    with pytest.raises(ConfigError, match=key):
        load()


@pytest.mark.parametrize("key", REQUIRED)
def test_a_whitespace_only_value_counts_as_missing(monkeypatch, key):
    fill(monkeypatch, **{key: "   "})

    with pytest.raises(ConfigError, match=key):
        load()


def test_values_are_stripped(monkeypatch):
    fill(monkeypatch, AWS_PROFILE=" example-profile\n", AWS_REGION="\tus-west-2 ")

    assert load() == Settings(profile="example-profile", region="us-west-2")


def test_only_the_aws_pair_comes_from_the_environment(monkeypatch):
    """The model ids are code. A stale BEDROCK_MODEL_ID in someone's shell must have no
    effect at all, rather than silently selecting a model the route cannot serve."""
    fill(monkeypatch)
    monkeypatch.setenv("BEDROCK_MODEL_ID", "some.retired-model")
    monkeypatch.setenv("BEDROCK_SUB_MODEL_ID", "another.retired-model")

    settings = load()

    assert settings.model_id == MODEL_ID
    assert settings.sub_model_id == SUB_MODEL_ID


def test_the_model_ids_default_from_the_module_constants(monkeypatch):
    fill(monkeypatch)

    assert load() == Settings(profile="example-profile", region="us-east-1")
    assert load().model_id == MODEL_ID


def test_the_model_constants_suit_the_routes_that_use_them():
    """The OpenAI-compatible endpoint serves only openai.* ids; Converse serves the
    rest. Swapping one constant for the other is the mistake this catches."""
    assert OPENAI_MODEL_ID.startswith("openai.")
    assert not MODEL_ID.startswith("openai.")
    assert not SUB_MODEL_ID.startswith("openai.")


def test_overrides_win_over_the_environment(monkeypatch):
    fill(monkeypatch)

    settings = load(aws_profile="other-profile", aws_region="eu-west-1")

    assert settings == Settings(profile="other-profile", region="eu-west-1")


@pytest.mark.parametrize(
    "override",
    [
        {"profile": "x"},
        {"AWS_PROFILE": "x"},
        {"typo": "x"},
        {"bedrock_model_id": "x"},
        {"model_id": "x"},
    ],
)
def test_an_override_that_is_not_a_known_env_key_is_rejected(monkeypatch, override):
    """Overrides match the lowercased *env* key. Accepting one silently would read as
    if it worked; bedrock_model_id is listed because it used to be real."""
    fill(monkeypatch)

    with pytest.raises(ConfigError, match="unknown override"):
        load(**override)


def test_a_model_id_can_still_be_chosen_in_code(monkeypatch):
    fill(monkeypatch)

    settings = dataclasses.replace(load(), model_id="amazon.nova-micro-v1:0")

    assert settings.model_id == "amazon.nova-micro-v1:0"
    assert settings.profile == "example-profile"


def test_settings_cannot_be_mutated_after_loading(monkeypatch):
    fill(monkeypatch)
    settings = load()

    with pytest.raises(dataclasses.FrozenInstanceError):
        settings.model_id = "something-else"  # ty: ignore[invalid-assignment]
