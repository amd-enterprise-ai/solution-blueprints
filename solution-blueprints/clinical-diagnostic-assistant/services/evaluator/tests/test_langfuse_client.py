# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import MagicMock

from app.langfuse_client import LangfuseRunClient


def test_get_dataset_delegates_to_underlying_client():
    client = LangfuseRunClient(public_key="pk", secret_key="sk", host="http://fake")
    client._client = MagicMock()
    fake_dataset = MagicMock()
    client._client.get_dataset.return_value = fake_dataset

    result = client.get_dataset("ddx-benchmark")

    client._client.get_dataset.assert_called_once_with("ddx-benchmark")
    assert result is fake_dataset


def test_flush_calls_through_to_underlying_client():
    client = LangfuseRunClient(public_key="pk", secret_key="sk", host="http://fake")
    client._client = MagicMock()

    client.flush()

    client._client.flush.assert_called_once()
