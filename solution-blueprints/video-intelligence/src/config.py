# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Configuration, sourced from the environment."""

import os
from pathlib import Path

# Display title, passed in by the chart from its com.amd.aim.title annotation.
APP_TITLE = os.environ.get("APP_TITLE", "Video Intelligence")

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
VIDEOS_DIR = DATA_DIR / "videos"
KEYFRAMES_DIR = DATA_DIR / "keyframes"
TRACKED_DIR = DATA_DIR / "tracked"
CHROMA_DIR = DATA_DIR / "chroma"
DB_PATH = DATA_DIR / "app.db"

# Inference services (OpenAI-compatible vLLM for VLM/LLM/embeddings).
VLM_BASE_URL = os.environ.get("VLM_BASE_URL", "http://127.0.0.1:30082/v1")
VLM_MODEL = os.environ.get("VLM_MODEL", "Qwen/Qwen3-VL-8B-Instruct")
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "http://127.0.0.1:30081/v1")
LLM_MODEL = os.environ.get("LLM_MODEL", "Qwen/Qwen3-32B")
API_KEY = os.environ.get("LLM_API_KEY", "EMPTY")
# Embedding services are vLLM servers exposing an OpenAI-compatible /v1/embeddings
# endpoint. Text uses the plain "input" form; keyframe images use the chat-style
# "messages" form with an image_url (CLIP image encoder).
EMBED_TEXT_URL = os.environ.get("EMBED_TEXT_URL", "http://127.0.0.1:8100")
EMBED_TEXT_MODEL = os.environ.get("EMBED_TEXT_MODEL", "BAAI/bge-m3")
EMBED_IMAGE_URL = os.environ.get("EMBED_IMAGE_URL", "http://127.0.0.1:8101")
EMBED_IMAGE_MODEL = os.environ.get("EMBED_IMAGE_MODEL", "openai/clip-vit-base-patch32")
TRACK_URL = os.environ.get("TRACK_URL", "http://127.0.0.1:8102")
# When set (e.g. by the Helm chart pointing at aimchart-chromadb), use a remote ChromaDB
# over HTTP instead of the embedded on-disk client.
CHROMA_URL = os.environ.get("CHROMA_URL", "")

# Segmentation defaults (overridable at runtime via the settings API and recorded per video).
CHUNK_SECONDS = float(os.environ.get("CHUNK_SECONDS", "10"))
FRAMES_PER_CHUNK = int(os.environ.get("FRAMES_PER_CHUNK", "8"))

# Recursive summarization: number of consecutive segments grouped into one scene.
SCENE_FANIN = int(os.environ.get("SCENE_FANIN", "5"))

# Hybrid retrieval: per-modality candidate counts and fused result count.
RETRIEVAL_TOP_K = int(os.environ.get("RETRIEVAL_TOP_K", "20"))
HYBRID_TOP_N = int(os.environ.get("HYBRID_TOP_N", "12"))

# Above this many segments an exhaustive question falls back to retrieval; the full
# timeline would not fit in context.
FULL_SCAN_MAX_SEGMENTS = int(os.environ.get("FULL_SCAN_MAX_SEGMENTS", "150"))

# Whole-timeline answers run long; analysis writes a line per segment and needs the most.
ANSWER_MAX_TOKENS = int(os.environ.get("ANSWER_MAX_TOKENS", "4096"))
ANALYSIS_MAX_TOKENS = int(os.environ.get("ANALYSIS_MAX_TOKENS", "8192"))

# Longest side of the frames handed to the VLM, and of the stored keyframes. Small detail
# is only a few pixels wide once a 1080p frame is scaled down, and below roughly this width
# it is gone before the model sees it.
FRAME_MAX_SIDE = int(os.environ.get("FRAME_MAX_SIDE", "1280"))
UI_DIR = Path(os.environ.get("UI_DIR", "/app/ui_dist"))

# Clips added and indexed at startup when the library lacks them, listed in library order
# (top first). Unset SAMPLES_DIR to start with an empty library.
SAMPLES_DIR = os.environ.get("SAMPLES_DIR", "")
SAMPLE_VIDEOS = [s.strip() for s in os.environ.get("SAMPLE_VIDEOS", "").split(",") if s.strip()]
# How long sample indexing waits for the model services before trying anyway. First-time
# model loads can outlast the init container's wait.
SAMPLES_WAIT_S = float(os.environ.get("SAMPLES_WAIT_S", "3600"))
REQUEST_TIMEOUT_S = float(os.environ.get("REQUEST_TIMEOUT_S", "300"))

# Default domain system prompt; overridable at runtime via the settings API.
DEFAULT_DOMAIN_PROMPT = (
    "You are a video analysis assistant. Describe and reason about video content accurately "
    "and specifically: people, vehicles, objects, scene type, on-screen text, actions, and "
    "notable events such as collisions or unusual activity. Always reference timestamps in "
    "seconds. Do not invent details that are not present."
)
