# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
One-time (or re-run-after-dataset-changes) script: uploads
ddx_dataset/cases.jsonl into Langfuse as a dataset, one item per case, with
the full case JSON as the item's `input` -- app/runner.py's `_build_task`
and `_build_evaluator` closures (invoked per-item by the SDK's
`dataset.run_experiment()`) each parse that same `item.input` JSON back into
a CaseRecord via `CaseRecord.model_validate(...)`, so this script and those
closures must agree on this shape.

Usage:
    python seed_dataset.py
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict

DATASET_NAME = "ddx-benchmark"
DEFAULT_CASES_PATH = Path(__file__).resolve().parent / "ddx_dataset" / "cases.jsonl"


def seed(cases_path: Path, client: Any) -> int:
    client.create_dataset(name=DATASET_NAME)
    count = 0
    with cases_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            case: Dict[str, Any] = json.loads(line)
            client.create_dataset_item(dataset_name=DATASET_NAME, input=case, id=case["id"])
            count += 1
    client.flush()
    return count


def main() -> None:
    from langfuse import Langfuse

    client = Langfuse(
        public_key=os.environ["LANGFUSE_PUBLIC_KEY"],
        secret_key=os.environ["LANGFUSE_SECRET_KEY"],
        host=os.environ.get("LANGFUSE_HOST", "http://localhost:80"),
    )
    count = seed(DEFAULT_CASES_PATH, client)
    print(f"Seeded {count} cases into Langfuse dataset '{DATASET_NAME}'.")


if __name__ == "__main__":
    main()
