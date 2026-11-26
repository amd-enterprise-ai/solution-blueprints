# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json
import os
import re
import sys
import urllib.parse
from pathlib import Path

import requests
from agentic_translation import select_translate_method
from flask import Flask, Response, request, send_from_directory, stream_with_context
from langchain.chat_models import init_chat_model
from prompts import (
    CRITIQUE_SYSTEM_MESSAGE,
    JUDGE_SYSTEM_MESSAGE,
    JUDGEMENT_PROMPT,
    PROMPT_HISTORY,
    REFLECTION_PROMPT,
    TRANSLATION_INSTRUCTION,
    TRANSLATION_PROMPT,
    TRANSLATOR_SYSTEM_MESSAGE,
)
from werkzeug.exceptions import RequestEntityTooLarge

INIT_RETRIES = 10

FRONTEND_DIR = os.environ.get("FRONTEND_DIR", "/app/frontend/dist")
app = Flask(__name__, static_folder=None)

llm = None

models_url = os.environ["LLM_API_BASE_URL"] + "/models"
if "LLM_API_KEY" in os.environ:
    headers = {"Authorization": f"Bearer {os.environ['LLM_API_KEY']}"}
else:
    headers = {}

ASR_ENABLED = os.environ.get("ASR_ENABLED", "false").lower() == "true"
ASR_BASE_URL = os.environ.get("ASR_BASE_URL", "")
ASR_MODEL = os.environ.get("ASR_MODEL", "Qwen/Qwen3-ASR-1.7B")
ASR_API_KEY = os.environ.get("ASR_API_KEY", "")
MAX_AUDIO_UPLOAD_BYTES = int(os.environ.get("MAX_AUDIO_UPLOAD_BYTES", 25 * 1024 * 1024))
MAX_AUDIO_DURATION_SECONDS = int(os.environ.get("MAX_AUDIO_DURATION_SECONDS", 300))
ALLOWED_AUDIO_MIME_TYPES = {
    "audio/aiff",
    "audio/flac",
    "audio/mpeg",
    "audio/ogg",
    "audio/wav",
    "audio/x-aiff",
}
ALLOWED_AUDIO_EXTENSIONS = {".aif", ".aiff", ".aifc", ".flac", ".mp3", ".ogg", ".wav"}
app.config["MAX_CONTENT_LENGTH"] = MAX_AUDIO_UPLOAD_BYTES


def init_llm():
    """Initialize the LLM

    Fetches the model information from the model listing endpoint"""
    global llm

    r = requests.get(models_url, headers=headers, timeout=0.5)
    if r.status_code == 200:
        try:
            if "LLM_MODEL" in os.environ:
                model_name = os.environ["LLM_MODEL"]
            else:
                model_name = r.json()["data"][0]["id"]
            llm = init_chat_model(
                model=model_name,
                model_provider="openai",
                base_url=os.environ["LLM_API_BASE_URL"],
                api_key=os.environ.get("LLM_API_KEY", "dummy"),
            )
        except (requests.exceptions.JSONDecodeError, KeyError, IndexError):
            print(f"Invalid response format: {r.content}", file=sys.stderr)
            raise RuntimeError(f"Failed to retrieve model name, Invalid response format: {r.content}")
    else:
        print(f"Failed to retrieve model name, status code: {r.status_code}, response: {r.content}", file=sys.stderr)
        raise RuntimeError(f"Failed to retrieve model name, status code: {r.status_code}, response: {r.content}")


@app.route("/health", methods=["GET"])
def health_check():
    return Response("OK", status=200)


def dependencies_ready():
    """Return whether all configured model services can accept requests."""
    try:
        llm_response = requests.get(models_url, headers=headers, timeout=0.5)
        if llm_response.status_code != 200:
            return False

        if ASR_ENABLED:
            if not ASR_BASE_URL:
                return False
            asr_response = requests.get(
                ASR_BASE_URL.rstrip("/") + "/models",
                headers={"Authorization": f"Bearer {ASR_API_KEY}"} if ASR_API_KEY else {},
                timeout=0.5,
            )
            if asr_response.status_code != 200:
                return False
    except requests.exceptions.RequestException:
        return False

    return True


def dependencies_unavailable_response():
    return Response("Model services are still starting", status=503)


@app.route("/asr-status", methods=["GET"])
def asr_status():
    return Response(
        json.dumps(
            {
                "enabled": ASR_ENABLED,
                "max_upload_bytes": MAX_AUDIO_UPLOAD_BYTES,
                "max_duration_seconds": MAX_AUDIO_DURATION_SECONDS,
            }
        ),
        status=200,
        mimetype="application/json",
    )


@app.errorhandler(RequestEntityTooLarge)
def request_entity_too_large(_error):
    return Response(
        json.dumps({"error": f"Audio uploads must be {MAX_AUDIO_UPLOAD_BYTES // (1024 * 1024)} MiB or smaller."}),
        status=413,
        mimetype="application/json",
    )


@app.route("/prompt-defaults", methods=["GET"])
def prompt_defaults():
    return Response(
        json.dumps(
            {
                "translator_system_message": TRANSLATOR_SYSTEM_MESSAGE,
                "translation_prompt": TRANSLATION_PROMPT,
                "translation_instruction": TRANSLATION_INSTRUCTION,
                "prompt_history": PROMPT_HISTORY,
                "critique_system_message": CRITIQUE_SYSTEM_MESSAGE,
                "reflection_prompt": REFLECTION_PROMPT,
                "judge_system_message": JUDGE_SYSTEM_MESSAGE,
                "judgement_prompt": JUDGEMENT_PROMPT,
            }
        ),
        status=200,
        mimetype="application/json",
    )


@app.route("/readiness", methods=["GET"])
def readiness_check():
    if dependencies_ready():
        return Response("OK", status=200)
    return dependencies_unavailable_response()


@app.route("/transcribe", methods=["POST"])
def transcribe():
    """Transcribe an uploaded audio file with the configured ASR service."""
    if not dependencies_ready():
        return dependencies_unavailable_response()

    if not ASR_ENABLED or not ASR_BASE_URL:
        return Response(
            json.dumps({"error": "Voice transcription is disabled for this deployment."}),
            status=503,
            mimetype="application/json",
        )

    audio = request.files.get("audio")
    if audio is None or not audio.filename:
        return Response(
            json.dumps({"error": "An audio file is required."}),
            status=400,
            mimetype="application/json",
        )

    filename = audio.filename.lower()
    extension = Path(filename).suffix
    mimetype = (audio.mimetype or "").lower()
    if extension not in ALLOWED_AUDIO_EXTENSIONS and mimetype not in ALLOWED_AUDIO_MIME_TYPES:
        return Response(
            json.dumps({"error": "Unsupported audio format. Upload WAV, AIFF/AIFC, MP3, FLAC, or OGG audio."}),
            status=415,
            mimetype="application/json",
        )

    audio.stream.seek(0, 2)
    audio_size = audio.stream.tell()
    audio.stream.seek(0)
    if audio_size == 0:
        return Response(json.dumps({"error": "The audio file is empty."}), status=400, mimetype="application/json")
    if audio_size > MAX_AUDIO_UPLOAD_BYTES:
        return Response(
            json.dumps({"error": f"Audio uploads must be {MAX_AUDIO_UPLOAD_BYTES // (1024 * 1024)} MiB or smaller."}),
            status=413,
            mimetype="application/json",
        )

    endpoint = urllib.parse.urljoin(ASR_BASE_URL.rstrip("/") + "/", "audio/transcriptions")
    try:
        response = requests.post(
            endpoint,
            files={"file": (audio.filename, audio.stream, audio.mimetype or "audio/wav")},
            data={"model": ASR_MODEL},
            headers={"Authorization": f"Bearer {ASR_API_KEY}"} if ASR_API_KEY else {},
            timeout=300,
        )
        if response.status_code >= 400:
            print(
                f"ASR service returned HTTP {response.status_code}: {response.text[:500]}",
                file=sys.stderr,
            )
            return Response(
                json.dumps(
                    {
                        "error": (
                            f"ASR service returned HTTP {response.status_code}. "
                            "Check that the ASR service is ready and supports this audio format."
                        )
                    }
                ),
                status=502,
                mimetype="application/json",
            )
        result = response.json()
        transcript = result.get("text", "").strip()
        # Qwen3-ASR may emit language metadata together with its text marker.
        # Remove only the malformed marker sequence, preserving ordinary text
        # such as "language English" when it is part of the transcript.
        transcript = re.sub(r"\blanguage\s+[^<\r\n]*<asr_text>", " ", transcript, flags=re.IGNORECASE)
        transcript = re.sub(r"<asr_text>", " ", transcript, flags=re.IGNORECASE)
        transcript = re.sub(r"[ \t]{2,}", " ", transcript).strip()
        if not transcript:
            return Response(
                json.dumps({"error": "ASR service returned an empty transcript."}),
                status=502,
                mimetype="application/json",
            )
        return Response(json.dumps({"text": transcript}), status=200, mimetype="application/json")
    except (requests.exceptions.RequestException, ValueError) as e:
        print(f"Failed to transcribe audio: {e}", file=sys.stderr)
        return Response(
            json.dumps({"error": "Unable to reach the ASR service."}),
            status=502,
            mimetype="application/json",
        )


@app.route("/translate", methods=["POST"])
def translate():
    """Translate the source_text from source_language to target_language."""
    if not dependencies_ready():
        return dependencies_unavailable_response()

    try:
        data = request.get_json()
        missing_fields = []
        if "context" not in data:
            missing_fields.append("context")
        else:
            for field in ["source_language", "target_language", "source_text"]:
                if field not in data["context"]:
                    missing_fields.append(f"context.{field}")

        if missing_fields:
            print("Received invalid JSON payload:", data, file=sys.stderr)
            return Response(
                f"Missing required fields in JSON payload: {', '.join(missing_fields)}",
                status=400,
            )
    except Exception as e:
        print(f"Failed to parse JSON payload: {e}", file=sys.stderr)
        return Response("Failed to parse JSON payload", status=400)

    if llm is None:
        try:
            init_llm()
        except Exception as e:
            print(f"Failed to initialize LLM: {e}", file=sys.stderr)
            return Response("Failed to initialize LLM", status=500)

    def generate():
        for agent, content in select_translate_method(llm=llm, **data):
            yield json.dumps({"agent": agent, "content": content}) + "\n"

    try:
        return Response(stream_with_context(generate()), mimetype="application/x-ndjson")
    except Exception as e:
        print(f"Failed to generate response: {e}", file=sys.stderr)
        return Response("Failed to generate response due to internal error", status=500)


@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def frontend(path):
    """Serve the built React UI while leaving API routes explicit above."""
    if not dependencies_ready():
        return dependencies_unavailable_response()

    base_dir = Path(FRONTEND_DIR).resolve()
    decoded_path = urllib.parse.unquote(path or "")
    normalized_path = os.path.normpath(decoded_path.replace("\\", "/"))
    if normalized_path in (".", ""):
        normalized_path = ""
    normalized_parts = [part for part in normalized_path.split("/") if part]
    if normalized_path.startswith("/") or any(part == ".." for part in normalized_parts):
        return send_from_directory(FRONTEND_DIR, "index.html")

    safe_path = Path(*normalized_parts) if normalized_parts else Path()
    requested = (base_dir / safe_path).resolve()
    if normalized_parts:
        try:
            safe_relative_path = requested.relative_to(base_dir)
        except ValueError:
            return send_from_directory(FRONTEND_DIR, "index.html")
        if requested.is_file():
            return send_from_directory(FRONTEND_DIR, safe_relative_path.as_posix())
    return send_from_directory(FRONTEND_DIR, "index.html")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ["API_PORT"]))
