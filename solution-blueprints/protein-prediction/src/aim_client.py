# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Call the OpenFold3 AIM ``POST /predict`` endpoint."""

import httpx

# Longer than the AIM request cap (600s) so this client still reads the response.
DEFAULT_TIMEOUT_SECONDS = 660.0


def predict(base_url: str, body: dict, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> dict:
    """Return ``{"ok": True, "payload": ...}`` or ``{"ok": False, "message": ...}``."""
    url = base_url.rstrip("/") + "/predict"
    try:
        response = httpx.post(url, json={"data": body}, timeout=timeout)
    except httpx.TimeoutException:
        return {"ok": False, "message": "Prediction timed out"}
    except httpx.HTTPError as exc:
        return {"ok": False, "message": f"Inference service unreachable: {exc}"}

    payload = _json_or_text(response)
    if response.status_code == 429:
        return {"ok": False, "message": "Inference service is busy"}
    if response.status_code >= 400:
        return {"ok": False, "message": _message(payload, response.text)}
    if isinstance(payload, dict) and payload.get("error"):
        return {"ok": False, "message": _message(payload, "Prediction failed")}
    if not isinstance(payload, dict):
        return {"ok": False, "message": "Inference service returned an unexpected response"}
    return {"ok": True, "payload": payload}


def _json_or_text(response: httpx.Response) -> dict | str:
    try:
        body = response.json()
    except ValueError:
        return response.text
    if isinstance(body, dict) and isinstance(body.get("data"), dict) and "structures" not in body:
        return body["data"]
    return body if isinstance(body, dict) else response.text


def _message(payload: dict | str, fallback: str) -> str:
    if isinstance(payload, dict):
        message = payload.get("message") or payload.get("detail") or payload.get("error")
        if isinstance(message, str) and message and message != "true":
            return message
    if isinstance(payload, str) and payload.strip():
        return payload.strip()[:500]
    return fallback
