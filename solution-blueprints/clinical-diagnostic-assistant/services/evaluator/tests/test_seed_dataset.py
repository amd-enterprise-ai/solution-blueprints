# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

# Add parent directory to path to import seed_dataset
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from seed_dataset import DATASET_NAME, seed  # noqa: E402


def test_seed_creates_dataset_and_one_item_per_case(tmp_path):
    cases_path = tmp_path / "cases.jsonl"
    cases = [{"id": "0001", "input": {"text": "note 1"}}, {"id": "0002", "input": {"text": "note 2"}}]
    cases_path.write_text("\n".join(json.dumps(c) for c in cases) + "\n", encoding="utf-8")

    client = MagicMock()

    count = seed(cases_path, client)

    assert count == 2
    client.create_dataset.assert_called_once_with(name=DATASET_NAME)
    assert client.create_dataset_item.call_count == 2
    client.create_dataset_item.assert_any_call(dataset_name=DATASET_NAME, input=cases[0], id="0001")
    client.flush.assert_called_once()


def test_seed_skips_blank_lines(tmp_path):
    cases_path = tmp_path / "cases.jsonl"
    cases_path.write_text('{"id": "0001", "input": {}}\n\n', encoding="utf-8")

    client = MagicMock()
    count = seed(cases_path, client)

    assert count == 1
