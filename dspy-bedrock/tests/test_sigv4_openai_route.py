"""Route C: DSPy's native OpenAI provider pointed at Bedrock's OpenAI-compatible
endpoint, authenticated with SigV4 from an AWS profile.

No AWS calls: credentials are faked and the transport is a stub, so what is being
tested is the signing and the wiring, not Bedrock itself.
"""

import dspy
import pytest
from botocore.credentials import Credentials
from dspy import lm15
from dspy._vendor.lm15.transports import TransportRequest

from dspy_bedrock.sigv4 import AsyncSigV4Transport, SigV4Transport, _signed_headers

BASE_URL = "https://bedrock-runtime.us-east-1.amazonaws.com/openai/v1"
URL = f"{BASE_URL}/chat/completions"


class FakeCredentials:
    def get_frozen_credentials(self):
        return Credentials("AKIAEXAMPLE", "secretexample", "tokenexample")


class StubTransport:
    """Captures the request instead of sending it."""

    def __init__(self):
        self.seen = []

    def stream(self, request):
        self.seen.append(request)

        return "sent"

    def close(self):
        pass


def transport(cls=SigV4Transport, inner=None):
    return cls(
        region="us-east-1",
        inner=inner if inner is not None else StubTransport(),
        credentials=FakeCredentials(),
    )


def headers_for(body=b'{"model":"m"}', extra=()):
    return {
        name.lower(): value
        for name, value in _signed_headers(
            FakeCredentials(), "us-east-1", "POST", URL, list(extra), body
        )
    }


def test_signs_with_sigv4_for_the_bedrock_service():
    signed = headers_for()

    assert signed["authorization"].startswith("AWS4-HMAC-SHA256 ")
    assert "/us-east-1/bedrock/aws4_request" in signed["authorization"]
    assert signed["host"] == "bedrock-runtime.us-east-1.amazonaws.com"


def test_forwards_the_session_token():
    assert headers_for()["x-amz-security-token"] == "tokenexample"


def test_drops_a_bearer_token_the_provider_would_have_set():
    # OpenAIChatLM always sets Authorization: Bearer; leaving it would break the
    # signature and leak whatever placeholder key was configured
    signed = headers_for(extra=[("authorization", "Bearer placeholder")])

    assert "Bearer" not in signed["authorization"]
    assert "placeholder" not in signed["authorization"]


def test_keeps_headers_the_provider_needs():
    signed = headers_for(extra=[("content-type", "application/json")])

    assert signed["content-type"] == "application/json"


def test_a_different_body_produces_a_different_signature():
    # proves the body is actually covered by the signature
    assert (
        headers_for(b'{"a":1}')["authorization"]
        != headers_for(b'{"a":2}')["authorization"]
    )


def test_transport_signs_then_delegates():
    stub = StubTransport()
    signing = transport(inner=stub)

    request = TransportRequest(
        method="POST", url=URL, headers=[("content-type", "application/json")], body=b"{}"
    )

    assert signing.stream(request) == "sent"
    assert len(stub.seen) == 1

    sent = {name.lower(): value for name, value in stub.seen[0].headers}
    assert sent["authorization"].startswith("AWS4-HMAC-SHA256 ")


async def test_async_transport_signs_then_delegates():
    class AsyncStub:
        def __init__(self):
            self.seen = []

        async def stream(self, request):
            self.seen.append(request)

            return "sent"

    stub = AsyncStub()
    signing = transport(AsyncSigV4Transport, inner=stub)

    request = TransportRequest(method="POST", url=URL, headers=[], body=b"{}")

    assert await signing.stream(request) == "sent"
    sent = {name.lower(): value for name, value in stub.seen[0].headers}
    assert "AWS4-HMAC-SHA256" in sent["authorization"]


def test_native_openai_provider_accepts_the_signing_transport():
    """The point of route C: a real lm15 provider, not a custom engine."""
    provider = lm15.OpenAIChatLM(
        base_url=BASE_URL,
        transport=transport(),
        api_key="unused-under-sigv4",
    )

    lm = dspy.LM("openai.gpt-oss-120b-1:0", engine=provider, temperature=0, max_tokens=32)

    assert lm.model == "openai.gpt-oss-120b-1:0"
    # streaming is part of the ProviderLM contract, unlike our boto3 Converse engine
    assert hasattr(provider, "stream")


def test_missing_profile_credentials_fail_loudly():
    from botocore.exceptions import ProfileNotFound

    from dspy_bedrock.sigv4 import _credentials

    with pytest.raises(ProfileNotFound):
        _credentials("definitely-not-a-real-profile-xyz", "us-east-1")
