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


def load(**overrides: str) -> Settings:
    load_dotenv()

    def required(key: str) -> str:
        value = overrides.get(key.lower()) or os.environ.get(key, "")

        if not value.strip():
            raise ConfigError(
                f"{key} is not set. Copy .env.example to .env and fill it in; "
                f"see README.md for which Bedrock model ids work."
            )

        return value.strip()

    model_id = required("BEDROCK_MODEL_ID")

    return Settings(
        profile=required("AWS_PROFILE"),
        region=required("AWS_REGION"),
        model_id=model_id,
        # falls back to the main model so the sub-model is optional
        sub_model_id=(os.environ.get("BEDROCK_SUB_MODEL_ID") or "").strip() or model_id,
    )
