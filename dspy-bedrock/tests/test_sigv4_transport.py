"""Transport construction, lifecycle and credential freshness.

Companion to test_sigv4_openai_route.py, which covers the signature itself and the
wiring into lm15.OpenAIChatLM. No AWS: credentials are doubles, the inner transport
is a stub, and the profile path replaces ``boto3.Session``.
"""

import boto3
import pytest
from botocore.credentials import Credentials
from dspy._vendor.lm15.transports import TransportRequest

from dspy_bedrock.sigv4 import (
    AsyncSigV4Transport,
    SigV4Transport,
    _credentials,
    _signed_headers,
)

URL = "https://bedrock-runtime.us-east-1.amazonaws.com/openai/v1/chat/completions"

OWNED_BY_SIGV4 = ("authorization", "x-amz-date", "x-amz-security-token", "host")

STALE = [
    ("Authorization", "Bearer placeholder"),
    ("X-Amz-Date", "19700101T000000Z"),
    ("x-amz-security-token", "stale-token"),
    ("host", "example.invalid"),
    ("content-type", "application/json"),
]


class RotatingCredentials:
    """Stands in for a refreshable profile: every freeze hands back a new key."""

    def __init__(self):
        self.calls = 0

    def get_frozen_credentials(self):
        self.calls += 1

        return Credentials(
            f"AKIAIOSFODNN7EXAMPL{self.calls}", "secretexample", "tokenexample"
        )


class StubTransport:
    def __init__(self):
        self.seen, self.closed = [], 0

    def stream(self, request):
        self.seen.append(request)

        return "sent"

    def close(self):
        self.closed += 1


def session_resolving(credentials):
    class FakeSession:
        def __init__(self, profile_name, region_name):
            pass

        def get_credentials(self):
            return credentials

    return FakeSession


def signed(headers=(), credentials=None):
    pairs = _signed_headers(
        credentials or RotatingCredentials(),
        "us-east-1",
        "POST",
        URL,
        list(headers),
        b"{}",
    )

    return [(name.lower(), value) for name, value in pairs]


def test_headers_sigv4_owns_are_replaced_not_duplicated():
    result = signed(STALE)
    names = [name for name, _ in result]
    by_name = dict(result)

    assert [names.count(name) for name in OWNED_BY_SIGV4] == [1, 1, 1, 1]
    assert by_name["authorization"].startswith("AWS4-HMAC-SHA256 ")
    assert by_name["x-amz-date"] != "19700101T000000Z"
    assert by_name["x-amz-security-token"] == "tokenexample"
    assert by_name["host"] == "bedrock-runtime.us-east-1.amazonaws.com"
    assert by_name["content-type"] == "application/json"


def test_credentials_are_frozen_per_request_so_rotation_is_picked_up():
    credentials = RotatingCredentials()

    first = dict(signed(credentials=credentials))["authorization"]
    second = dict(signed(credentials=credentials))["authorization"]

    assert credentials.calls == 2
    assert "AKIAIOSFODNN7EXAMPL1/" in first
    assert "AKIAIOSFODNN7EXAMPL2/" in second


@pytest.mark.parametrize("cls", [SigV4Transport, AsyncSigV4Transport])
def test_refuses_to_construct_without_a_profile_or_credentials(cls):
    with pytest.raises(ValueError, match="profile"):
        cls()


@pytest.mark.parametrize("cls", [SigV4Transport, AsyncSigV4Transport])
def test_a_profile_resolves_credentials_through_boto3(cls, monkeypatch):
    resolved = Credentials("AKIAIOSFODNN7EXAMPLE", "secretexample", "tokenexample")
    monkeypatch.setattr(boto3, "Session", session_resolving(resolved))

    signing = cls(profile="example-profile", inner=StubTransport())

    assert signing._credentials is resolved


def test_a_profile_that_resolves_nothing_says_how_to_fix_it(monkeypatch):
    monkeypatch.setattr(boto3, "Session", session_resolving(None))

    with pytest.raises(RuntimeError, match="AWS_PROFILE"):
        _credentials("example-profile", "us-east-1")


def test_leaving_the_context_closes_the_inner_transport():
    inner = StubTransport()

    with SigV4Transport(inner=inner, credentials=RotatingCredentials()) as signing:
        signing.stream(TransportRequest(method="POST", url=URL, headers=[], body=b"{}"))

    assert len(inner.seen) == 1
    assert inner.closed == 1


async def test_closing_the_async_transport_closes_the_inner_one():
    class AsyncStub:
        def __init__(self):
            self.closed = 0

        async def aclose(self):
            self.closed += 1

    inner = AsyncStub()

    await AsyncSigV4Transport(inner=inner, credentials=RotatingCredentials()).aclose()

    assert inner.closed == 1
