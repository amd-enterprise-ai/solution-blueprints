# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Downloads the current SNOMED CT US Edition RF2 release via NLM's UMLS Terminology
Services (UTS) Download + Release API, using the same UMLS_API_KEY already used
to download the MedCAT model (services/../scripts/download_medcat_model.sh).

  1. GET  https://uts-ws.nlm.nih.gov/releases?releaseType=snomed-ct-us-edition&current=true
       -> discovers the current release's downloadUrl (no auth required for this step).
  2. GET  https://uts-ws.nlm.nih.gov/download?url=<downloadUrl>&apiKey=<UMLS_API_KEY>
       -> streams the actual zip, which DOES require a valid API key (an invalid key
          returns HTTP 401 with a JSON UnauthorizedError body).

Idempotent by file presence on disk, same idiom as scripts/download_medcat_model.sh —
skips the download entirely if the destination file already exists.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

import requests

logger = logging.getLogger(__name__)

RELEASES_URL = "https://uts-ws.nlm.nih.gov/releases"
DOWNLOAD_URL = "https://uts-ws.nlm.nih.gov/download"
RELEASE_TYPE = "snomed-ct-us-edition"


# Matches the apiKey query parameter wherever a URL ends up in a message.
_API_KEY_PARAM = re.compile(r"(apiKey=)[^&\s'\"]+", re.IGNORECASE)


def _redact(text: str) -> str:
    return _API_KEY_PARAM.sub(r"\1<redacted>", text)


def _describe(exc: BaseException) -> str:
    """Exception type and, when there is one, the HTTP status -- deliberately NOT str(exc).

    requests embeds the full request URL in its exception messages ("... for url: ...",
    "Max retries exceeded with url: ..."), and the download URL carries the UMLS API key
    as a query parameter, so str(exc) would leak the key into the Job's logs.
    """
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return f"{type(exc).__name__} (HTTP {status})" if status is not None else type(exc).__name__


class SnomedDownloadError(Exception):
    """Raised for any download failure. Its message never contains the UMLS API key:
    callers pass _describe(exc) rather than str(exc), and the message is redacted here
    as a second line of defence."""

    def __init__(self, message: str) -> None:
        super().__init__(_redact(message))


def _discover_release_url() -> tuple[str, str]:
    """Returns (downloadUrl, fileName) for the current SNOMED CT US Edition release."""
    try:
        resp = requests.get(RELEASES_URL, params={"releaseType": RELEASE_TYPE, "current": "true"}, timeout=30)
        resp.raise_for_status()
        releases = resp.json()
        if not releases:
            raise SnomedDownloadError(f"No current release found for releaseType={RELEASE_TYPE!r}")
        release = releases[0]
        logger.info("[SNOMED] Current release: %s (%s)", release.get("fileName"), release.get("releaseVersion"))
        return release["downloadUrl"], release["fileName"]
    except SnomedDownloadError:
        raise
    except (requests.exceptions.RequestException, ValueError, KeyError) as exc:
        raise SnomedDownloadError(f"Failed to discover the current SNOMED CT release: {_describe(exc)}") from exc


def download_snomed(dest_dir: Path, api_key: str) -> Path:
    """
    Downloads the current SNOMED CT US Edition release into dest_dir.
    Returns the local zip path. No-op if a matching file already exists there.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)

    download_url, file_name = _discover_release_url()
    dest_path = dest_dir / file_name

    if dest_path.exists():
        logger.info("[SNOMED] Already present at %s — skipping download.", dest_path)
        return dest_path

    logger.info("[SNOMED] Downloading %s ...", file_name)
    try:
        with requests.get(
            DOWNLOAD_URL, params={"url": download_url, "apiKey": api_key}, stream=True, timeout=(30, 600)
        ) as resp:
            if resp.status_code == 401:
                raise SnomedDownloadError(
                    "UMLS_API_KEY was rejected by NLM's download API (HTTP 401). "
                    "Confirm it's a valid key from https://uts.nlm.nih.gov/uts/edit-profile."
                )
            resp.raise_for_status()

            tmp_path = dest_path.with_suffix(dest_path.suffix + ".part")
            with open(tmp_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=1024 * 1024):
                    f.write(chunk)
            os.replace(tmp_path, dest_path)
    except SnomedDownloadError:
        raise
    except requests.exceptions.RequestException as exc:
        # `from None`: the original exception's message carries the URL with the API key,
        # which a chained cause would print in any traceback.
        raise SnomedDownloadError(f"SNOMED download failed: {_describe(exc)}") from None

    logger.info("[SNOMED] Saved to %s", dest_path)
    return dest_path
