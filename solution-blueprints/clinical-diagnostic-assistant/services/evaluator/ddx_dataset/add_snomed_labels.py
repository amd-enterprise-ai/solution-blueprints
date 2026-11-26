# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
One-time script: for every case in cases.jsonl with a non-null golden_ddx,
calls the already-running medcat-service's POST /api/process for each
diagnosis label's free text, and writes a review CSV with the top suggested
SNOMED CUI per label.

This does NOT modify cases.jsonl. A human must review
snomed_suggestions_review.csv (filling in or correcting approved_snomed_cui
for each row) before merge_snomed_labels.py folds the results in.

Usage:
    python add_snomed_labels.py [--medcat-url http://localhost:8004]
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

CASES_PATH = Path(__file__).resolve().parent / "cases.jsonl"
OUTPUT_PATH = Path(__file__).resolve().parent / "snomed_suggestions_review.csv"

FIELDNAMES = [
    "case_id",
    "rank",
    "icd10",
    "label",
    "suggested_snomed_cui",
    "suggested_concept_name",
    "approved_snomed_cui",
]


async def suggest_snomed(client: httpx.AsyncClient, label: str) -> Dict[str, Optional[str]]:
    """Call medcat-service's /api/process for one label's text, return the
    highest-accuracy entity's cui + display name, or {"cui": None, "name":
    None} if MedCAT found nothing (or the service reported an error)."""
    resp = await client.post("/api/process", json={"content": {"text": label}})
    resp.raise_for_status()
    data = resp.json()
    result = data.get("result", {})
    if not result.get("success", True):
        return {"cui": None, "name": None}

    annotations = result.get("annotations", [])
    if isinstance(annotations, dict):
        annotations = [annotations]

    best: Optional[Dict[str, Any]] = None
    for ann_dict in annotations:
        if not isinstance(ann_dict, dict):
            continue
        for entity in ann_dict.values():
            acc = float(entity.get("acc", 0.0))
            if best is None or acc > float(best.get("acc", 0.0)):
                best = entity

    if best is None:
        return {"cui": None, "name": None}
    return {"cui": best.get("cui"), "name": best.get("pretty_name") or best.get("source_value")}


async def build_review_rows(client: httpx.AsyncClient) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with CASES_PATH.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            case = json.loads(line)
            ddx = case.get("ddx")
            if not ddx or not ddx.get("golden_ddx"):
                continue
            for entry in ddx["golden_ddx"]:
                suggestion = await suggest_snomed(client, entry["label"])
                rows.append(
                    {
                        "case_id": case["id"],
                        "rank": entry["rank"],
                        "icd10": "|".join(entry["icd10"]),
                        "label": entry["label"],
                        "suggested_snomed_cui": suggestion["cui"] or "",
                        "suggested_concept_name": suggestion["name"] or "",
                        "approved_snomed_cui": "",
                    }
                )
    return rows


async def main(medcat_url: str) -> None:
    async with httpx.AsyncClient(base_url=medcat_url.rstrip("/"), timeout=30.0) as client:
        rows = await build_review_rows(client)

    with OUTPUT_PATH.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)

    print(f"Wrote {len(rows)} suggestions to {OUTPUT_PATH}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--medcat-url", default="http://localhost:8004", help="Base URL of medcat-service")
    args = parser.parse_args()
    asyncio.run(main(args.medcat_url))
