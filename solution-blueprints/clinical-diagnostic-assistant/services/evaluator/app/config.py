# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings

_SERVICE_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    orchestrator_base_url: str = Field("http://localhost:8003", env="ORCHESTRATOR_BASE_URL")

    llm_base_url: str = Field("http://localhost:8000", env="LLM_BASE_URL")
    llm_model: str = Field("google/medgemma-27b-it", env="LLM_MODEL")
    llm_timeout: float = Field(120.0, env="LLM_TIMEOUT")

    eval_concurrency: int = Field(5, env="EVAL_CONCURRENCY")

    langfuse_public_key: str = Field("", env="LANGFUSE_PUBLIC_KEY")
    langfuse_secret_key: str = Field("", env="LANGFUSE_SECRET_KEY")
    langfuse_host: str = Field("http://localhost:80", env="LANGFUSE_HOST")
    # The SDK builds dataset_run_url from langfuse_host, which is the internal
    # Docker hostname it needs to actually reach the API -- not a URL a human
    # can click. When set, run_evaluation_from_config rewrites that prefix to
    # this externally-reachable one before returning the summary.
    langfuse_public_url: str = Field("", env="LANGFUSE_PUBLIC_URL")
    langfuse_webhook_secret: str = Field("", env="LANGFUSE_WEBHOOK_SECRET")

    rubric_path: str = Field("ddx_dataset/rubric.json", env="RUBRIC_PATH")

    log_level: str = Field("INFO", env="LOG_LEVEL")

    def resolved_rubric_path(self) -> Path:
        p = Path(self.rubric_path)
        return p if p.is_absolute() else _SERVICE_ROOT / p

    model_config = {"env_file": ".env", "case_sensitive": False}


settings = Settings()
