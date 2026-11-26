# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""The UMLS API key travels as a query parameter on the download URL, and requests puts
that URL into its exception messages -- none of it may reach SnomedDownloadError (which
main.py logs) or its exception chain."""

import traceback

import download_snomed
import pytest
import requests
from download_snomed import SnomedDownloadError
from download_snomed import download_snomed as run_download

SECRET = "UMLS-SECRET-KEY-1234"
LEAKY_URL = f"https://uts-ws.nlm.nih.gov/download?url=https%3A%2F%2Fx%2Fsnomed.zip&apiKey={SECRET}"


class _FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        raise requests.exceptions.HTTPError(
            f"{self.status_code} Server Error: boom for url: {LEAKY_URL}", response=self
        )


def _assert_no_secret(err: BaseException) -> None:
    rendered = "".join(traceback.format_exception(type(err), err, err.__traceback__))
    assert SECRET not in str(err)
    assert SECRET not in rendered


@pytest.fixture
def _release(monkeypatch):
    monkeypatch.setattr(download_snomed, "_discover_release_url", lambda: ("https://x/snomed.zip", "snomed.zip"))


def test_http_error_message_omits_api_key(tmp_path, monkeypatch, _release):
    monkeypatch.setattr(download_snomed.requests, "get", lambda *a, **k: _FakeResponse(500))
    with pytest.raises(SnomedDownloadError) as info:
        run_download(tmp_path, SECRET)
    assert "HTTPError (HTTP 500)" in str(info.value)
    _assert_no_secret(info.value)


def test_connection_error_message_omits_api_key(tmp_path, monkeypatch, _release):
    def _boom(*a, **k):
        raise requests.exceptions.ConnectionError(f"Max retries exceeded with url: {LEAKY_URL}")

    monkeypatch.setattr(download_snomed.requests, "get", _boom)
    with pytest.raises(SnomedDownloadError) as info:
        run_download(tmp_path, SECRET)
    assert "ConnectionError" in str(info.value)
    _assert_no_secret(info.value)


def test_error_message_is_redacted_as_a_safety_net():
    assert SECRET not in str(SnomedDownloadError(f"anything {LEAKY_URL}"))
    assert "apiKey=<redacted>" in str(SnomedDownloadError(f"anything {LEAKY_URL}"))
