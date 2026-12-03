"""Settings loading. These never touch AWS, and never read a real .env: load_dotenv is
neutralised and every key is set explicitly, so they behave identically on a developer
machine with a populated .env and on CI, which has none."""

import dataclasses

import pytest

from dspy_bedrock import config
from dspy_bedrock.config import ConfigError, Settings, load

REQUIRED = ("AWS_PROFILE", "AWS_REGION", "BEDROCK_MODEL_ID")
VALUES = {
    "AWS_PROFILE": "example-profile",
    "AWS_REGION": "us-east-1",
    "BEDROCK_MODEL_ID": "amazon.nova-lite-v1:0",
}


@pytest.fixture(autouse=True)
def hermetic_env(monkeypatch):
    """load() calls load_dotenv(), which reads whatever .env sits next to the project;
    a test that passes only because that file exists is a test of the machine."""
    monkeypatch.setattr(config, "load_dotenv", lambda *_, **__: None)

    for key in (*REQUIRED, "BEDROCK_SUB_MODEL_ID"):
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
    fill(
        monkeypatch,
        AWS_PROFILE=" example-profile\n",
        AWS_REGION="\tus-west-2 ",
        BEDROCK_MODEL_ID=" amazon.nova-pro-v1:0 ",
    )

    assert load() == Settings(
        profile="example-profile",
        region="us-west-2",
        model_id="amazon.nova-pro-v1:0",
        sub_model_id="amazon.nova-pro-v1:0",
    )


def test_overrides_win_over_the_environment(monkeypatch):
    fill(monkeypatch)

    settings = load(
        aws_profile="other-profile",
        aws_region="eu-west-1",
        bedrock_model_id="other.model",
    )

    assert settings == Settings(
        profile="other-profile",
        region="eu-west-1",
        model_id="other.model",
        sub_model_id="other.model",
    )


@pytest.mark.parametrize(
    "override", [{"profile": "x"}, {"model_id": "x"}, {"AWS_PROFILE": "x"}, {"typo": "x"}]
)
def test_an_override_not_named_after_the_env_key_is_rejected(monkeypatch, override):
    """Overrides match the lowercased *env* key, not the Settings field. Accepting
    load(model_id=...) silently would read as if it worked and return the env value."""
    fill(monkeypatch)

    with pytest.raises(ConfigError, match="unknown override"):
        load(**override)


def test_the_sub_model_can_be_overridden_too(monkeypatch):
    fill(monkeypatch)

    assert load(bedrock_sub_model_id="amazon.nova-micro-v1:0").sub_model_id == (
        "amazon.nova-micro-v1:0"
    )


@pytest.mark.parametrize("value", [None, "", "   "])
def test_an_unset_or_blank_sub_model_falls_back_to_the_main_model(monkeypatch, value):
    fill(monkeypatch, BEDROCK_SUB_MODEL_ID=value)

    assert load().sub_model_id == VALUES["BEDROCK_MODEL_ID"]


def test_the_sub_model_is_used_when_set(monkeypatch):
    fill(monkeypatch, BEDROCK_SUB_MODEL_ID=" amazon.nova-micro-v1:0 ")

    assert load().sub_model_id == "amazon.nova-micro-v1:0"


def test_settings_cannot_be_mutated_after_loading(monkeypatch):
    fill(monkeypatch)
    settings = load()

    with pytest.raises(dataclasses.FrozenInstanceError):
        settings.model_id = "something-else"  # ty: ignore[invalid-assignment]
