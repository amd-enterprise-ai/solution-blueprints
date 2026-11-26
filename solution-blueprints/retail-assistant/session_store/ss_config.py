# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import os

# --- Storage (Postgres — source of truth for history + context) ---
POSTGRES_HOST = os.getenv("POSTGRES_HOST", "localhost")
POSTGRES_PORT = int(os.getenv("POSTGRES_PORT", "5432"))
POSTGRES_DB = os.getenv("POSTGRES_DB", "retail_assistant")
POSTGRES_USER = os.getenv("POSTGRES_USER", "session_store")
POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "")

# --- Redis cache (optional; service degrades to Postgres-only if unreachable) ---
REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_DB = int(os.getenv("REDIS_DB", "0"))
REDIS_PASSWORD = os.getenv("REDIS_PASSWORD") or None
REDIS_TTL_SECONDS = int(os.getenv("REDIS_TTL_SECONDS", "3600"))
# how many most-recent messages we keep hot in the redis list per session
CACHE_WINDOW = int(os.getenv("CACHE_WINDOW", "50"))

# --- HTTP ---
HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8003"))

# default page size for GET /messages when caller doesn't pass limit
DEFAULT_HISTORY_LIMIT = int(os.getenv("DEFAULT_HISTORY_LIMIT", "20"))
