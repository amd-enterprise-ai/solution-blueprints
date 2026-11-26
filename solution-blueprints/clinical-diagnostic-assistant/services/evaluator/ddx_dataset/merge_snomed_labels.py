# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Reads a human-reviewed snomed_suggestions_review.csv (see add_snomed_labels.py)
and merges its approved_snomed_cui column into cases.jsonl as a new
golden_ddx[].snomed field, alongside the existing (untouched) icd10 field.

Usage:
    python merge_snomed_labels.py
    (then re-run build_splits.py to validate + regenerate splits/ and cases.parquet)
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Dict, List, Tuple

DEFAULT_CASES_PATH = Path(__file__).resolve().parent / "cases.jsonl"
DEFAULT_REVIEW_PATH = Path(__file__).resolve().parent / "snomed_suggestions_review.csv"


def _load_approved_codes(review_csv_path: Path) -> Dict[Tuple[str, int], List[str]]:
    approved: Dict[Tuple[str, int], List[str]] = {}
    with review_csv_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            key = (row["case_id"], int(row["rank"]))
            raw = row.get("approved_snomed_cui", "").strip()
            approved[key] = [c.strip() for c in raw.split("|") if c.strip()] if raw else []
    return approved


def merge(cases_path: Path = DEFAULT_CASES_PATH, review_csv_path: Path = DEFAULT_REVIEW_PATH) -> None:
    approved = _load_approved_codes(review_csv_path)

    lines = cases_path.read_text(encoding="utf-8").splitlines()
    merged_lines = []
    for line in lines:
        if not line.strip():
            merged_lines.append(line)
            continue
        case = json.loads(line)
        ddx = case.get("ddx")
        if ddx and ddx.get("golden_ddx"):
            for entry in ddx["golden_ddx"]:
                key = (case["id"], entry["rank"])
                entry["snomed"] = approved.get(key, [])
        merged_lines.append(json.dumps(case, ensure_ascii=False))

    cases_path.write_text("\n".join(merged_lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    parser.add_argument("--review-csv", type=Path, default=DEFAULT_REVIEW_PATH)
    args = parser.parse_args()
    merge(cases_path=args.cases, review_csv_path=args.review_csv)
    print(f"Merged approved SNOMED codes from {args.review_csv} into {args.cases}")
    print("Now re-run: python build_splits.py")
