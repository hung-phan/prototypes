"""A DSPy 3.5 engine that talks to Bedrock Converse through boto3.

DSPy 3.5 replaced litellm with a native engine layer (``dspy.lm15``), but it ships
no Bedrock provider - ``lm15`` has AnthropicLM, OpenAIChatLM, GeminiLM and XaiLM and
nothing for Bedrock. The documented Bedrock recipe is an "application-owned
exception" that still calls litellm underneath.

This engine implements the same public contract, ``complete(Request) -> Response``,
directly on boto3, so Bedrock works with no litellm in the dependency tree.

Unsupported features are refused before the API call rather than silently dropped: a
request that quietly loses its tools or its response_format produces a wrong answer
instead of an error.
"""

import asyncio
from collections.abc import AsyncIterator, Iterator
from dataclasses import replace
from typing import Any

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import (
    ClientError,
    NoCredentialsError,
    ProfileNotFound,
    ReadTimeoutError,
)
from botocore.exceptions import (
    ConnectionError as BotoConnectionError,
)
from dspy import lm15
from dspy._vendor.lm15.types import StreamEvent

# Bedrock's stopReason vocabulary -> lm15's FinishReason vocabulary.
_FINISH_REASONS: dict[str, lm15.FinishReason] = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "tool_call",
    "content_filtered": "content_filter",
    "guardrail_intervened": "content_filter",
}

# Config fields Bedrock's inferenceConfig covers. Anything else must be refused.
_SUPPORTED = frozenset({"max_tokens", "temperature", "top_p", "stop"})


def _client(profile: str, region: str, timeout: int):
    # Session resolves credentials from the named profile; no keys are read here.
    session = boto3.Session(profile_name=profile, region_name=region)

    return session.client(
        "bedrock-runtime",
        config=BotoConfig(
            read_timeout=timeout,
            connect_timeout=10,
            # DSPy owns retries via LM(num_retries=...); don't retry twice.
            retries={"max_attempts": 1, "mode": "standard"},
        ),
    )


def _to_converse(request: lm15.Request) -> dict[str, Any]:
    """Map a canonical lm15 Request onto Converse arguments, refusing what we cannot
    represent."""
    if request.tools:
        raise lm15.UnsupportedFeatureError(
            "this Bedrock engine does not forward provider tools; DSPy's ChatAdapter, "
            "ReAct, RLM and Flex all drive tools as text, so they do not need them"
        )

    if request.system is not None and not isinstance(request.system, str):
        raise lm15.UnsupportedFeatureError("system prompt must be a string")

    config = request.config
    unrepresentable = replace(
        config, **{field: None for field in _SUPPORTED if hasattr(config, field)}
    )

    if unrepresentable != replace(
        lm15.Config(), **{field: None for field in _SUPPORTED if hasattr(config, field)}
    ):
        raise lm15.UnsupportedFeatureError(
            f"Bedrock Converse here supports only {sorted(_SUPPORTED)}; "
            f"got a request setting something else"
        )

    messages = []

    for message in request.messages:
        if message.role not in {"user", "assistant"}:
            raise lm15.UnsupportedFeatureError(
                f"Converse accepts only user and assistant turns, got {message.role!r}"
            )

        # checking message.text alone is not enough: it is the aggregate, so a message
        # mixing a TextPart with an ImagePart passes that check and then has no .text
        # on the image part
        if not all(isinstance(part, lm15.TextPart) for part in message.parts):
            raise lm15.UnsupportedFeatureError(
                "only text parts are supported; this engine refuses media rather than "
                "silently dropping it"
            )

        if message.text is None:
            raise lm15.UnsupportedFeatureError("only text messages are supported")

        messages.append(
            {
                "role": message.role,
                "content": [
                    {"text": part.text}
                    for part in message.parts
                    if isinstance(part, lm15.TextPart) and part.text
                ],
            }
        )

    inference: dict[str, Any] = {}

    if config.max_tokens is not None:
        inference["maxTokens"] = config.max_tokens
    if config.temperature is not None:
        inference["temperature"] = config.temperature
    if config.top_p is not None:
        inference["topP"] = config.top_p
    if config.stop:
        inference["stopSequences"] = list(config.stop)

    arguments: dict[str, Any] = {"modelId": request.model, "messages": messages}

    if request.system is not None:
        arguments["system"] = [{"text": request.system}]
    if inference:
        arguments["inferenceConfig"] = inference

    return arguments


def _from_converse(body: dict[str, Any], model: str) -> lm15.Response:
    content = body.get("output", {}).get("message", {}).get("content", [])
    text = "".join(block["text"] for block in content if "text" in block)

    if not text:
        raise lm15.UnsupportedFeatureError("Converse returned no text content")

    usage = body.get("usage", {})

    return lm15.Response(
        id=body.get("ResponseMetadata", {}).get("RequestId"),
        model=model,
        message=lm15.Message(role="assistant", parts=(lm15.TextPart(text=text),)),
        finish_reason=_FINISH_REASONS.get(body.get("stopReason", ""), "error"),
        usage=lm15.Usage(
            input_tokens=usage.get("inputTokens", 0),
            output_tokens=usage.get("outputTokens", 0),
            total_tokens=usage.get("totalTokens", 0),
        ),
    )


def _translate(error: Exception) -> lm15.LM15Error:
    """Map botocore failures onto lm15's error taxonomy so DSPy retries the right
    ones and gives up on the rest."""
    if isinstance(error, (NoCredentialsError, ProfileNotFound)):
        return lm15.MissingCredentialError(
            str(error),
            provider="bedrock",
            env_keys=("AWS_PROFILE", "AWS_REGION"),
            credential_hint="set AWS_PROFILE in .env to a profile in ~/.aws/config",
        )

    if isinstance(error, ReadTimeoutError):
        return lm15.TimeoutError(str(error), provider="bedrock")

    if isinstance(error, BotoConnectionError):
        return lm15.ProviderError(str(error), provider="bedrock")

    if isinstance(error, ClientError):
        code = error.response.get("Error", {}).get("Code", "")
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")

        by_code: dict[str, type[lm15.LM15Error]] = {
            "AccessDeniedException": lm15.AuthError,
            "UnrecognizedClientException": lm15.AuthError,
            "ExpiredTokenException": lm15.AuthError,
            "ThrottlingException": lm15.RateLimitError,
            "ValidationException": lm15.InvalidRequestError,
            "ResourceNotFoundException": lm15.InvalidRequestError,
            "ModelTimeoutException": lm15.TimeoutError,
            "ServiceUnavailableException": lm15.ServerError,
            "InternalServerException": lm15.ServerError,
        }

        selected = by_code.get(code)

        if selected is None:
            selected = (
                lm15.ServerError
                if isinstance(status, int) and status >= 500
                else lm15.ProviderError
            )

        return selected(str(error), provider="bedrock", status=status)

    return lm15.ProviderError(str(error), provider="bedrock")


class BedrockConverseEngine:
    """Synchronous engine. One engine owns one boto3 client.

    ``client`` is an injection point: pass a double to exercise the mapping without
    AWS credentials or spend.
    """

    def __init__(
        self,
        profile: str | None = None,
        region: str | None = None,
        timeout: int = 60,
        *,
        client=None,
    ):
        if client is None:
            if profile is None or region is None:
                raise ValueError("pass profile and region, or an explicit client")

            client = _client(profile, region, timeout)

        self._client = client

    def complete(self, request: lm15.Request) -> lm15.Response:
        arguments = _to_converse(request)

        try:
            body = self._client.converse(**arguments)
        except lm15.LM15Error:
            raise
        except Exception as error:
            raise _translate(error) from error

        return _from_converse(body, model=request.model)

    def stream(self, request: lm15.Request) -> Iterator[StreamEvent]:
        """Without this, dspy.streamify refuses the engine outright:
        "The sync engine does not support streaming".

        Maps Bedrock's ConverseStream event shapes onto lm15's stream events. Only
        contentBlockDelta text is forwarded; a reasoning or tool delta would need its
        own Delta type, and _to_converse refuses tools before we get here anyway.
        """
        arguments = _to_converse(request)

        try:
            response = self._client.converse_stream(**arguments)
        except lm15.LM15Error:
            raise
        except Exception as error:
            raise _translate(error) from error

        yield lm15.StreamStartEvent(model=request.model)

        finish_reason: str = "stop"
        usage = lm15.Usage(input_tokens=0, output_tokens=0, total_tokens=0)

        try:
            for event in response.get("stream", ()):
                if delta := event.get("contentBlockDelta"):
                    text = delta.get("delta", {}).get("text")

                    if text:
                        yield lm15.StreamDeltaEvent(delta=lm15.TextDelta(text=text))

                elif stop := event.get("messageStop"):
                    finish_reason = _FINISH_REASONS.get(
                        stop.get("stopReason", ""), "error"
                    )

                elif metadata := event.get("metadata"):
                    counts = metadata.get("usage", {})
                    usage = lm15.Usage(
                        input_tokens=counts.get("inputTokens", 0),
                        output_tokens=counts.get("outputTokens", 0),
                        total_tokens=counts.get("totalTokens", 0),
                    )
        except lm15.LM15Error:
            raise
        except Exception as error:
            raise _translate(error) from error

        yield lm15.StreamEndEvent(finish_reason=finish_reason, usage=usage)


class AsyncBedrockConverseEngine:
    """boto3 has no native asyncio client, so the blocking call runs on a worker
    thread. Cancelling the await does not abort the in-flight HTTP request.

    Composed rather than subclassed: an async ``complete`` is not a valid override of
    a sync one, and DSPy keeps the two engines as a pair anyway.
    """

    def __init__(
        self,
        profile: str | None = None,
        region: str | None = None,
        timeout: int = 60,
        *,
        client=None,
    ):
        self._sync = BedrockConverseEngine(profile, region, timeout, client=client)

    async def complete(self, request: lm15.Request) -> lm15.Response:
        return await asyncio.to_thread(self._sync.complete, request)

    async def stream(self, request: lm15.Request) -> AsyncIterator[StreamEvent]:
        """dspy.streamify drives the async engine, so streaming needs this as well as
        the sync version.

        botocore's event stream is a blocking iterator, so each pull is handed to a
        worker thread. A sentinel marks exhaustion because StopIteration cannot cross
        a thread boundary.
        """
        iterator = await asyncio.to_thread(lambda: iter(self._sync.stream(request)))

        def pull() -> StreamEvent | None:
            # None marks exhaustion: StopIteration cannot cross a thread boundary
            return next(iterator, None)

        while (event := await asyncio.to_thread(pull)) is not None:
            yield event
