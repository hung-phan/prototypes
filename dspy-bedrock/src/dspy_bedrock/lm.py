"""Wiring a dspy.LM onto Bedrock, both routes.

Route A (``bedrock_lm``) uses the boto3 engine in this package: no litellm anywhere.
Route B (``bedrock_lm_via_litellm``) uses DSPy's optional litellm compatibility
engine, which is the route most existing Bedrock code already uses.
"""

from contextlib import AbstractContextManager
from typing import Any

import dspy

from dspy_bedrock.config import COMPOSE_MAX_TOKENS, OPENAI_MODEL_ID, Settings, load
from dspy_bedrock.engine import AsyncBedrockConverseEngine, BedrockConverseEngine


def bedrock_lm(
    settings: Settings | None = None,
    *,
    model_id: str | None = None,
    # None, not a number: the newer Anthropic models deprecate `temperature` outright
    # (Converse answers "`temperature` is deprecated for this model"), and dspy.LM
    # already treats None as unset, so nothing is sent unless a caller asks for one.
    temperature: float | None = None,
    max_tokens: int = 1024,
    cache: bool = True,
    num_retries: int = 2,
) -> dspy.LM:
    """A dspy.LM backed by boto3 Converse, with no litellm in the dependency tree.

    Engines are "borrowed": with a custom engine, DSPy refuses api_key, api_base and
    timeout, because the engine owns its own client.
    """
    settings = settings or load()

    return dspy.LM(
        model_id or settings.model_id,
        engine=BedrockConverseEngine(settings.profile, settings.region),
        async_engine=AsyncBedrockConverseEngine(settings.profile, settings.region),
        temperature=temperature,
        max_tokens=max_tokens,
        cache=cache,
        num_retries=num_retries,
    )


def bedrock_lm_via_litellm(
    settings: Settings | None = None,
    *,
    model_id: str | None = None,
    temperature: float | None = None,
    max_tokens: int = 1024,
    **litellm_kwargs,
) -> dspy.LM:
    """**The recommended route.** Needs `uv sync --extra litellm`.

    Zero custom code: it reaches every Bedrock model, streams, and takes litellm's
    Bedrock auth kwargs - including per-call `aws_access_key_id`/`aws_session_token`,
    which is how cross-account STS credentials are usually carried. The other two
    routes in this module exist to show what dropping litellm would cost; prefer this
    one unless you have a reason not to.

    engine="litellm" is explicit on purpose. The default "auto" prefers the native
    engine and would reject bedrock/ before any provider I/O, since 3.5 has no
    native Bedrock provider.
    """
    try:
        import litellm  # noqa: F401
    except ImportError as error:
        raise RuntimeError(
            "this route needs `uv sync --extra litellm`; bedrock_lm() is the "
            "litellm-free alternative"
        ) from error

    settings = settings or load()

    return dspy.LM(
        f"bedrock/{model_id or settings.model_id}",
        engine="litellm",
        aws_region_name=settings.region,
        aws_profile_name=settings.profile,
        temperature=temperature,
        max_tokens=max_tokens,
        **litellm_kwargs,
    )


def configure_litellm(settings: Settings | None = None, **kwargs) -> dspy.LM:
    """Install the recommended route as the global default."""
    lm = bedrock_lm_via_litellm(settings, **kwargs)

    dspy.configure(lm=lm, adapter=dspy.ChatAdapter(use_json_adapter_fallback=False))

    return lm


def compose_lm(settings: Settings | None = None, **kwargs) -> dspy.LM:
    """The LM for the surface-composing route: the default model, a bigger budget.

    See ``config.COMPOSE_MAX_TOKENS`` - 1024 truncates a composed surface mid-block.
    """
    return bedrock_lm_via_litellm(
        settings, max_tokens=COMPOSE_MAX_TOKENS, cache=False, **kwargs
    )


def compose_context(settings: Settings | None = None) -> AbstractContextManager[Any]:
    """The composing route's LM *and* adapter, so it does not inherit either.

    Pinning the adapter is not tidiness, it is a request count. Bedrock refuses
    litellm's native structured output for the composing model, so DSPy's default
    adapter spends two requests per run: one carrying a `json_schema` `response_format`,
    then litellm's retry without it. Measured 2 calls against 1 with the fallback off.
    `configure_litellm` installs that globally, but a caller who skips it would
    silently pay double.
    """
    return dspy.context(
        lm=compose_lm(settings),
        adapter=dspy.ChatAdapter(use_json_adapter_fallback=False),
    )


def openai_bedrock_lm(
    settings: Settings | None = None,
    *,
    model_id: str | None = None,
    temperature: float | None = None,
    max_tokens: int = 1024,
    cache: bool = True,
    num_retries: int = 2,
) -> dspy.LM:
    """The best route: DSPy's *native* OpenAI provider against Bedrock's
    OpenAI-compatible endpoint, signed with SigV4 from AWS_PROFILE.

    No litellm, no hand-written Converse mapping, and streaming comes free because
    OpenAIChatLM implements the full ProviderLM contract. Needs a model served on
    /openai/v1 - not every Bedrock model is.

    api_key is a placeholder: the transport replaces the Bearer header with a SigV4
    signature, but the provider insists on being given something.
    """
    from dspy import lm15

    from dspy_bedrock.sigv4 import AsyncSigV4Transport, SigV4Transport

    settings = settings or load()
    base_url = f"https://bedrock-runtime.{settings.region}.amazonaws.com/openai/v1"

    provider = lm15.OpenAIChatLM(
        base_url=base_url,
        transport=SigV4Transport(settings.profile, settings.region),
        api_key="unused-under-sigv4",
    )
    async_provider = lm15.AsyncOpenAIChatLM(
        base_url=base_url,
        transport=AsyncSigV4Transport(settings.profile, settings.region),
        api_key="unused-under-sigv4",
    )

    return dspy.LM(
        model_id or OPENAI_MODEL_ID,
        engine=provider,
        async_engine=async_provider,
        temperature=temperature,
        max_tokens=max_tokens,
        cache=cache,
        num_retries=num_retries,
    )


def configure(settings: Settings | None = None, **kwargs) -> dspy.LM:
    """Install the Bedrock LM as the global default and return it."""
    lm = bedrock_lm(settings, **kwargs)

    # use_json_adapter_fallback stays off so a malformed reply surfaces instead of
    # silently retrying through a second adapter and hiding the real failure
    dspy.configure(lm=lm, adapter=dspy.ChatAdapter(use_json_adapter_fallback=False))

    return lm
