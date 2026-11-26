# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from add_snomed_labels import suggest_snomed  # noqa: E402


async def test_suggest_snomed_returns_highest_confidence_entity():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "result": {
                    "success": True,
                    "annotations": [
                        {
                            "1": {"cui": "111", "pretty_name": "Low conf", "acc": 0.4},
                            "2": {"cui": "222", "pretty_name": "High conf", "acc": 0.9},
                        }
                    ],
                }
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        result = await suggest_snomed(client, "some diagnosis label")

    assert result == {"cui": "222", "name": "High conf"}


async def test_suggest_snomed_handles_no_annotations():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"result": {"success": True, "annotations": []}})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        result = await suggest_snomed(client, "unrecognizable text")

    assert result == {"cui": None, "name": None}


async def test_suggest_snomed_handles_service_error_result():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"result": {"success": False, "errors": ["boom"]}})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport, base_url="http://fake") as client:
        result = await suggest_snomed(client, "some label")

    assert result == {"cui": None, "name": None}
