# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import logging
import math
import os
import threading
import urllib.error
from contextlib import asynccontextmanager
from typing import Any, Dict, List

from fastapi import FastAPI, HTTPException
from ghds.clients import (
    discover_model,
    env_llm_api_key,
    env_llm_base_url,
    env_nli_model,
    make_chat,
    make_nli_predict,
    models_reachable,
)
from ghds.parallel import DEFAULT_CONCURRENCY
from ghds.pipeline import check_summary
from ghds.support import DEFAULT_THRESHOLD
from pydantic import BaseModel, Field, field_validator

log = logging.getLogger("ghds")
log.setLevel(logging.INFO)
if not log.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s: %(message)s"))
    log.addHandler(_handler)

_state: Dict[str, Any] = {"nli_predict": None, "nli_error": None}


def _load_nli():
    try:
        _state["nli_predict"] = make_nli_predict(env_nli_model())
    except Exception as ex:  # noqa: BLE001 - logged and shown by /ready instead of raised
        _state["nli_error"] = repr(ex)
        log.error("could not load the NLI model: %r", ex)


@asynccontextmanager
async def lifespan(app: FastAPI):
    threading.Thread(target=_load_nli, daemon=True).start()
    yield


app = FastAPI(title="aimchart-ghds", lifespan=lifespan)


class CheckRequest(BaseModel):
    source: str = Field(min_length=1)
    summary: str = Field(min_length=1)

    @field_validator("source", "summary")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must contain text, not only whitespace")
        return value


class Error(BaseModel):
    text: str
    reason: str


class CheckResponse(BaseModel):
    omission: List[Error]
    fabrication: List[Error]


def _support_threshold() -> float:
    """SUPPORT_THRESHOLD as a number between 0 and 1, or the built-in default when it is unset."""
    raw = os.environ.get("SUPPORT_THRESHOLD")
    if not raw:
        return DEFAULT_THRESHOLD
    try:
        value = float(raw)
    except ValueError:
        value = math.nan
    if not 0 <= value <= 1:
        raise HTTPException(status_code=503, detail=f"SUPPORT_THRESHOLD must be a number between 0 and 1, got {raw!r}")
    return value


def _llm_concurrency() -> int:
    """LLM_CONCURRENCY as a whole number of at least 1, or the default when it is unset."""
    raw = os.environ.get("LLM_CONCURRENCY")
    if not raw:
        return DEFAULT_CONCURRENCY
    if not raw.isdigit() or int(raw) < 1:
        raise HTTPException(
            status_code=503, detail=f"LLM_CONCURRENCY must be a whole number of at least 1, got {raw!r}"
        )
    return int(raw)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/ready")
def ready():
    if not models_reachable(env_llm_base_url(), env_llm_api_key()):
        raise HTTPException(status_code=503, detail="model still loading")
    if _state["nli_error"]:
        raise HTTPException(status_code=503, detail=f"the NLI model could not be loaded: {_state['nli_error']}")
    if _state["nli_predict"] is None:
        raise HTTPException(status_code=503, detail="model still loading")
    _support_threshold()
    _llm_concurrency()
    return {"status": "ready"}


@app.post("/v1/check", response_model=CheckResponse)
def check(req: CheckRequest):
    max_input_chars = int(os.environ.get("MAX_INPUT_CHARS", "100000"))
    if len(req.source) > max_input_chars or len(req.summary) > max_input_chars:
        raise HTTPException(
            status_code=413,
            detail=f"source and summary must each be at most {max_input_chars} characters",
        )

    predict = _state["nli_predict"]
    if predict is None:
        raise HTTPException(status_code=503, detail="model still loading")

    support_threshold = _support_threshold()
    max_concurrency = _llm_concurrency()
    try:
        chat = make_chat(env_llm_base_url(), discover_model(env_llm_base_url(), env_llm_api_key()), env_llm_api_key())
        errors = check_summary(req.source, req.summary, predict, chat, support_threshold, max_concurrency)
    except OSError as ex:  # URLError and timeouts
        reason = ex.reason if isinstance(ex, urllib.error.URLError) else ex
        raise HTTPException(status_code=502, detail=f"could not reach the LLM: {reason}") from ex
    except ValueError as ex:
        raise HTTPException(status_code=502, detail=f"could not parse the LLM reply: {ex}") from ex

    return CheckResponse.model_validate(errors)
