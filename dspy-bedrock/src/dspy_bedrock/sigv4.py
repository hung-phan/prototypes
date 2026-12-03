"""SigV4-signing transports, so DSPy's native OpenAI provider can call Bedrock's
OpenAI-compatible endpoint with an AWS profile instead of a bearer token.

Bedrock serves OpenAI Chat Completions at
``https://bedrock-runtime.{region}.amazonaws.com/openai/v1`` and accepts **either**
a Bedrock API key or AWS SigV4. ``lm15.OpenAIChatLM`` only knows how to send
``Authorization: Bearer``, but its ``transport`` is a bytes-in/bytes-out seam, so
signing there gets native-provider behaviour (including streaming) on profile
credentials - with no litellm and no reimplementation of the Converse mapping.

Signing covers the exact body bytes and the host, so nothing may modify the request
after ``add_auth``.
"""

from urllib.parse import urlsplit

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from dspy._vendor.lm15.transports import StdlibAsyncTransport, StdlibTransport

SERVICE = "bedrock"

# Set by SigV4 itself; re-sending ours would break the signature.
_STRIP = frozenset({"authorization", "x-amz-date", "x-amz-security-token", "host"})


def _signed_headers(
    credentials, region: str, method: str, url: str, headers, body: bytes
) -> list[tuple[str, str]]:
    kept = [(name, value) for name, value in headers if name.lower() not in _STRIP]

    request = AWSRequest(
        method=method,
        url=url,
        data=body,
        headers=dict(kept),
    )
    # frozen per request so a refreshable profile (SSO, assumed role) re-resolves
    SigV4Auth(credentials.get_frozen_credentials(), SERVICE, region).add_auth(request)

    signed = dict(request.headers)
    signed.setdefault("host", urlsplit(url).netloc)

    return list(signed.items())


def _credentials(profile: str, region: str):
    session = boto3.Session(profile_name=profile, region_name=region)
    credentials = session.get_credentials()

    if credentials is None:
        raise RuntimeError(
            f"profile {profile!r} resolved no AWS credentials; check AWS_PROFILE in .env"
        )

    return credentials


class SigV4Transport:
    """Wraps the stock transport and signs each request on the way out.

    ``credentials`` is an injection point for tests: a double avoids needing a real
    AWS profile.
    """

    def __init__(
        self,
        profile: str | None = None,
        region: str = "us-east-1",
        inner=None,
        *,
        credentials=None,
    ):
        if credentials is None:
            if profile is None:
                raise ValueError("pass a profile, or explicit credentials")

            credentials = _credentials(profile, region)

        self._credentials = credentials
        self._region = region
        self._inner = inner if inner is not None else StdlibTransport()

    def stream(self, request):
        request.headers = _signed_headers(
            self._credentials,
            self._region,
            request.method,
            request.url,
            request.headers,
            request.body,
        )

        return self._inner.stream(request)

    def close(self) -> None:
        self._inner.close()

    def __enter__(self):
        return self

    def __exit__(self, *_) -> None:
        self.close()


class AsyncSigV4Transport:
    def __init__(
        self,
        profile: str | None = None,
        region: str = "us-east-1",
        inner=None,
        *,
        credentials=None,
    ):
        if credentials is None:
            if profile is None:
                raise ValueError("pass a profile, or explicit credentials")

            credentials = _credentials(profile, region)

        self._credentials = credentials
        self._region = region
        self._inner = inner if inner is not None else StdlibAsyncTransport()

    async def stream(self, request):
        request.headers = _signed_headers(
            self._credentials,
            self._region,
            request.method,
            request.url,
            request.headers,
            request.body,
        )

        return await self._inner.stream(request)

    async def aclose(self) -> None:
        await self._inner.aclose()
