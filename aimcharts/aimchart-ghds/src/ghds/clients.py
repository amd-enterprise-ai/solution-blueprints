# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
#
# Builds the chat() and predict() callables used by the checks from environment variables.

import json
import os
import urllib.request

from .nli_wrap import make_predict

NLI_ID2LABEL = {0: "entailment", 1: "neutral", 2: "contradiction"}


def discover_model(base_url, api_key=None, timeout=10):
    headers = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(base_url.rstrip("/") + "/models", headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    return data["data"][0]["id"]


def models_reachable(base_url, api_key=None, timeout=5):
    try:
        headers = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(base_url.rstrip("/") + "/models", headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def make_chat(base_url, model, api_key=None):
    def chat(prompt, max_tokens=500):
        body = json.dumps(
            {
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
                "max_tokens": max_tokens,
            }
        ).encode()
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(base_url.rstrip("/") + "/chat/completions", data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.load(r)["choices"][0]["message"]["content"]

    return chat


def make_nli_predict(nli_model):
    return make_predict(nli_model, NLI_ID2LABEL)


def env_llm_base_url():
    return os.environ["LLM_BASE_URL"]


def env_llm_api_key():
    return os.environ.get("LLM_API_KEY") or None


def env_nli_model():
    return os.environ["NLI_MODEL"]
