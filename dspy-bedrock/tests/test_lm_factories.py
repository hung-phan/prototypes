"""The three LM factories and the two configure helpers.

No AWS call and no spend: dspy.LM construction, boto3 client creation and SigV4
credential resolution are all offline. They are not credential-free, though -
boto3.Session raises ProfileNotFound the moment it is handed a profile that does not
exist - so a throwaway profile is written under tmp_path and AWS_SHARED_CREDENTIALS_FILE
points at it, keeping the real ~/.aws out of the suite.
"""

import sys
from dataclasses import replace

import dspy
import pytest
from botocore.exceptions import ProfileNotFound
from dspy import lm15

from dspy_bedrock import config
from dspy_bedrock.config import Settings
from dspy_bedrock.engine import AsyncBedrockConverseEngine, BedrockConverseEngine
from dspy_bedrock.lm import (
    bedrock_lm,
    bedrock_lm_via_litellm,
    configure,
    configure_litellm,
    openai_bedrock_lm,
)
from dspy_bedrock.sigv4 import AsyncSigV4Transport, SigV4Transport

PROFILE = "example-profile"
REGION = "us-east-1"
MODEL = "amazon.nova-lite-v1:0"
NEEDS_LITELLM = "the litellm route needs `uv sync --extra litellm`"

SETTINGS = Settings(
    profile=PROFILE,
    region=REGION,
    model_id=MODEL,
    sub_model_id="amazon.nova-micro-v1:0",
)


@pytest.fixture(autouse=True)
def fake_profile(monkeypatch, tmp_path):
    credentials = tmp_path / "credentials"
    credentials.write_text(
        f"[{PROFILE}]\n"
        f"aws_access_key_id = AKIAEXAMPLE\n"
        f"aws_secret_access_key = secretexample\n"
    )
    settings_file = tmp_path / "config"
    settings_file.write_text(f"[profile {PROFILE}]\nregion = {REGION}\n")

    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(credentials))
    monkeypatch.setenv("AWS_CONFIG_FILE", str(settings_file))


@pytest.fixture
def env_settings(monkeypatch):
    """For the settings=None path. load() would otherwise read the developer's .env,
    which CI does not have."""
    monkeypatch.setattr(config, "load_dotenv", lambda *_, **__: None)
    monkeypatch.setenv("AWS_PROFILE", PROFILE)
    monkeypatch.setenv("AWS_REGION", REGION)
    monkeypatch.setenv("BEDROCK_MODEL_ID", MODEL)
    monkeypatch.delenv("BEDROCK_SUB_MODEL_ID", raising=False)


@pytest.fixture
def restored_dspy_settings():
    """configure() writes global dspy state shared with every other test in this
    worker."""
    previous_lm, previous_adapter = dspy.settings.lm, dspy.settings.adapter

    yield

    dspy.configure(lm=previous_lm, adapter=previous_adapter)


def test_bedrock_lm_borrows_a_boto3_engine_for_both_sync_and_async():
    lm = bedrock_lm(SETTINGS)

    assert lm.model == MODEL
    assert isinstance(lm.engine, BedrockConverseEngine)
    assert isinstance(lm.async_engine, AsyncBedrockConverseEngine)
    # temperature is None, not a number: the newer Anthropic models deprecate it, and
    # dspy.LM treats None as unset so nothing reaches the provider
    assert lm.kwargs == {"temperature": None, "max_tokens": 1024}
    assert lm.cache is True
    assert lm.num_retries == 2


def test_bedrock_lm_takes_the_explicit_model_id_over_the_settings_one():
    lm = bedrock_lm(SETTINGS, model_id="amazon.nova-pro-v1:0", max_tokens=64, cache=False)

    assert lm.model == "amazon.nova-pro-v1:0"
    assert lm.kwargs["max_tokens"] == 64
    assert lm.cache is False


def test_bedrock_lm_loads_settings_when_given_none(env_settings):
    """The model now comes from the module constant, not the environment."""
    assert bedrock_lm().model == config.MODEL_ID


def test_a_bad_profile_fails_at_construction_rather_than_on_first_call():
    with pytest.raises(ProfileNotFound):
        bedrock_lm(replace(SETTINGS, profile="no-such-profile"))


def test_the_litellm_route_prefixes_the_model_and_asks_for_the_engine_by_name():
    pytest.importorskip("litellm", reason=NEEDS_LITELLM)

    lm = bedrock_lm_via_litellm(SETTINGS, max_tokens=64, aws_session_token="tokenexample")

    assert lm.model == f"bedrock/{MODEL}"
    # the default engine="auto" would reject bedrock/: 3.5 has no native Bedrock provider
    assert lm.engine == "litellm"
    assert lm.kwargs == {
        "temperature": None,
        "max_tokens": 64,
        "aws_region_name": REGION,
        "aws_profile_name": PROFILE,
        "aws_session_token": "tokenexample",
    }


def test_the_litellm_route_names_the_extra_when_litellm_is_missing(monkeypatch):
    # None in sys.modules makes `import litellm` raise whether or not it is installed
    monkeypatch.setitem(sys.modules, "litellm", None)

    with pytest.raises(RuntimeError, match="--extra litellm"):
        bedrock_lm_via_litellm(SETTINGS)


def test_the_openai_route_points_a_native_provider_at_the_signed_endpoint():
    lm = openai_bedrock_lm(SETTINGS, model_id="openai.gpt-oss-120b-1:0")
    provider, async_provider = lm.engine, lm.async_engine

    assert lm.model == "openai.gpt-oss-120b-1:0"
    assert isinstance(provider, lm15.OpenAIChatLM)
    assert isinstance(async_provider, lm15.AsyncOpenAIChatLM)
    assert (
        provider.base_url == f"https://bedrock-runtime.{REGION}.amazonaws.com/openai/v1"
    )
    assert isinstance(provider.transport, SigV4Transport)
    assert isinstance(async_provider.transport, AsyncSigV4Transport)


def test_configure_installs_the_boto3_route_globally(restored_dspy_settings):
    lm = configure(SETTINGS)

    assert dspy.settings.lm is lm
    assert dspy.settings.adapter.use_json_adapter_fallback is False


def test_configure_litellm_installs_the_litellm_route_globally(restored_dspy_settings):
    pytest.importorskip("litellm", reason=NEEDS_LITELLM)

    lm = configure_litellm(SETTINGS)

    assert dspy.settings.lm is lm
    assert lm.model == f"bedrock/{MODEL}"
    assert dspy.settings.adapter.use_json_adapter_fallback is False


def test_compose_lm_raises_only_the_token_budget():
    """1024 truncates a composed surface mid-block. The model is no longer special-cased
    - that was only needed while the default was a small one."""
    pytest.importorskip("litellm", reason="needs `uv sync --extra litellm`")

    from dspy_bedrock.config import COMPOSE_MAX_TOKENS, MODEL_ID
    from dspy_bedrock.lm import compose_lm

    lm = compose_lm(Settings(profile="p", region="us-east-1"))

    assert lm.model == f"bedrock/{MODEL_ID}"
    assert lm.kwargs["max_tokens"] == COMPOSE_MAX_TOKENS
    assert COMPOSE_MAX_TOKENS > 1024


def test_compose_context_pins_the_adapter_as_well_as_the_lm():
    """Bedrock refuses litellm's native structured output for the composing model, so
    DSPy's default adapter spends two requests per run: one carrying a `json_schema`
    `response_format`, then litellm's retry without it. Measured 2 against 1."""
    pytest.importorskip("litellm", reason="needs `uv sync --extra litellm`")

    from dspy.dsp.utils.settings import settings

    from dspy_bedrock.config import MODEL_ID
    from dspy_bedrock.lm import compose_context

    with compose_context(Settings(profile="p", region="us-east-1")):
        adapter = settings.adapter
        model = settings.lm.model

    assert isinstance(adapter, dspy.ChatAdapter)
    assert adapter.use_json_adapter_fallback is False
    assert model == f"bedrock/{MODEL_ID}"
