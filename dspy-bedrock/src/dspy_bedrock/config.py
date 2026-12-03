"""Settings. Only the AWS profile and region come from .env; the model ids live here.

Credentials are never read here - AWS_PROFILE names a profile in ~/.aws/config and
boto3 resolves the actual credentials from it.

Model ids are code, not configuration. Which model a route can use is a property of
the route (the OpenAI-compatible endpoint serves only ``openai.*``, Converse serves the
rest), so an env var that can hold a model the route cannot serve only moves the failure
to run time. Change these constants, or pass ``model_id=`` to the factory.
"""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

# Converse and the litellm route. Cheap, fast, and streams.
MODEL_ID = "us.amazon.nova-lite-v1:0"

# RLM sub-queries and GEPA reflection, where the call count is high.
SUB_MODEL_ID = "us.amazon.nova-lite-v1:0"

# Only openai.* ids are served on bedrock-runtime's /openai/v1 endpoint.
OPENAI_MODEL_ID = "openai.gpt-oss-20b-1:0"

# Composing a surface is the one route where model strength shows: it has to invent a
# coherent set of backend readings AND pick a varied block structure in one pass. The
# nova-lite answer is valid but generic ("Deploy ID: 12345"), which reads as a mock
# rather than as a console. Worth ~20s and the extra cost on a route called once.
COMPOSE_MODEL_ID = "us.anthropic.claude-sonnet-4-6"

# A composed surface is a dozen nested objects, and 1024 silently truncates it mid-block.
COMPOSE_MAX_TOKENS = 4096


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    profile: str
    region: str
    model_id: str = MODEL_ID
    sub_model_id: str = SUB_MODEL_ID


_KEYS = ("AWS_PROFILE", "AWS_REGION")


def load(**overrides: str) -> Settings:
    """Override keys are the lowercased env var names, not the Settings field names:
    ``load(aws_profile="x")``, not ``load(profile="x")``. An unknown key raises rather
    than being ignored, because a silently dropped override reads as if it worked."""
    load_dotenv()

    allowed = {key.lower() for key in _KEYS}

    if unknown := sorted(set(overrides) - allowed):
        raise ConfigError(
            f"unknown override(s) {unknown}; expected any of {sorted(allowed)}"
        )

    def required(key: str) -> str:
        value = (overrides.get(key.lower()) or os.environ.get(key, "")).strip()

        if not value:
            raise ConfigError(
                f"{key} is not set. Copy .env.example to .env and fill it in."
            )

        return value

    return Settings(
        profile=required("AWS_PROFILE"),
        region=required("AWS_REGION"),
    )
