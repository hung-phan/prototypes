"""Settings. Only the AWS profile and region come from .env; the model ids live here.

Credentials are never read here - AWS_PROFILE names a profile in ~/.aws/config and
boto3 resolves the actual credentials from it.

Model ids are code, not configuration. Which model a route can use is a property of
the route (the OpenAI-compatible endpoint serves only ``openai.*``, Converse serves the
rest), so an env var that can hold a model the route cannot serve only moves the failure
to run time. Change these constants, or pass ``model_id=`` to the factory.

No sampling parameters live here either. ``temperature`` is simply not sent unless a
caller asks for one: the newer Anthropic models deprecate it (Converse answers
"``temperature`` is deprecated for this model" to any explicit value), and a default we
invent would have to be re-tuned per model for no gain. Omitting it lets each model use
its own.
"""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

# Converse and the litellm route. Inference-profile only, hence the `us.` prefix.
MODEL_ID = "us.anthropic.claude-opus-4-8"

# RLM sub-queries and GEPA reflection, where the call count is high: GEPA's auto_budget
# resolves to hundreds of program runs, so the sub-model is deliberately not the main
# one. Sonnet answers these signatures reliably; haiku-5-5 does not - it replies in
# prose and omits the adapter's field markers, which surfaces as an AdapterParseError.
SUB_MODEL_ID = "us.anthropic.claude-sonnet-4-6"

# Only openai.* ids are served on bedrock-runtime's /openai/v1 endpoint.
OPENAI_MODEL_ID = "openai.gpt-oss-20b-1:0"

# A composed surface is a dozen nested objects, and 1024 silently truncates it mid-block.
# There is no separate compose model any more: that existed only because nova-lite
# produced valid-but-generic surfaces ("Deploy ID: 12345"), and the default model is now
# strong enough that the token budget is the only thing the route still needs raised.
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
