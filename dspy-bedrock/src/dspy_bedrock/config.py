"""Settings loaded from .env. Credentials are never read here - AWS_PROFILE names a
profile and boto3 resolves credentials from it."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv


class ConfigError(RuntimeError):
    pass


@dataclass(frozen=True)
class Settings:
    profile: str
    region: str
    model_id: str
    sub_model_id: str


_KEYS = ("AWS_PROFILE", "AWS_REGION", "BEDROCK_MODEL_ID", "BEDROCK_SUB_MODEL_ID")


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

    def value_of(key: str) -> str:
        return (overrides.get(key.lower()) or os.environ.get(key, "")).strip()

    def required(key: str) -> str:
        if not (value := value_of(key)):
            raise ConfigError(
                f"{key} is not set. Copy .env.example to .env and fill it in; "
                f"see README.md for which Bedrock model ids work."
            )

        return value

    model_id = required("BEDROCK_MODEL_ID")

    return Settings(
        profile=required("AWS_PROFILE"),
        region=required("AWS_REGION"),
        model_id=model_id,
        sub_model_id=value_of("BEDROCK_SUB_MODEL_ID") or model_id,
    )
