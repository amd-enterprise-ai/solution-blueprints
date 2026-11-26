# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from merge_snomed_labels import merge  # noqa: E402


def test_merge_adds_snomed_field_from_approved_column(tmp_path):
    cases_path = tmp_path / "cases.jsonl"
    case = {
        "id": "0001",
        "ddx": {
            "golden_ddx": [
                {"rank": 1, "icd10": ["D63.1"], "label": "Anemia in chronic kidney disease"},
                {"rank": 2, "icd10": ["N18.9"], "label": "Chronic kidney disease, unspecified"},
            ]
        },
    }
    cases_path.write_text(json.dumps(case) + "\n", encoding="utf-8")

    review_path = tmp_path / "review.csv"
    with review_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "case_id",
                "rank",
                "icd10",
                "label",
                "suggested_snomed_cui",
                "suggested_concept_name",
                "approved_snomed_cui",
            ],
        )
        writer.writeheader()
        writer.writerow(
            {
                "case_id": "0001",
                "rank": "1",
                "icd10": "D63.1",
                "label": "Anemia in chronic kidney disease",
                "suggested_snomed_cui": "123456",
                "suggested_concept_name": "Anemia due to CKD",
                "approved_snomed_cui": "123456",
            }
        )
        writer.writerow(
            {
                "case_id": "0001",
                "rank": "2",
                "icd10": "N18.9",
                "label": "Chronic kidney disease, unspecified",
                "suggested_snomed_cui": "999999",
                "suggested_concept_name": "wrong match",
                "approved_snomed_cui": "",  # reviewer rejected the suggestion
            }
        )

    merge(cases_path=cases_path, review_csv_path=review_path)

    merged = json.loads(cases_path.read_text(encoding="utf-8").splitlines()[0])
    assert merged["ddx"]["golden_ddx"][0]["snomed"] == ["123456"]
    assert merged["ddx"]["golden_ddx"][1]["snomed"] == []
    assert merged["ddx"]["golden_ddx"][0]["icd10"] == ["D63.1"]  # untouched


def test_merge_supports_multiple_pipe_separated_codes(tmp_path):
    cases_path = tmp_path / "cases.jsonl"
    case = {"id": "0002", "ddx": {"golden_ddx": [{"rank": 1, "icd10": ["A00"], "label": "x"}]}}
    cases_path.write_text(json.dumps(case) + "\n", encoding="utf-8")

    review_path = tmp_path / "review.csv"
    with review_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "case_id",
                "rank",
                "icd10",
                "label",
                "suggested_snomed_cui",
                "suggested_concept_name",
                "approved_snomed_cui",
            ],
        )
        writer.writeheader()
        writer.writerow(
            {
                "case_id": "0002",
                "rank": "1",
                "icd10": "A00",
                "label": "x",
                "suggested_snomed_cui": "111",
                "suggested_concept_name": "x",
                "approved_snomed_cui": "111|222",
            }
        )

    merge(cases_path=cases_path, review_csv_path=review_path)

    merged = json.loads(cases_path.read_text(encoding="utf-8").splitlines()[0])
    assert merged["ddx"]["golden_ddx"][0]["snomed"] == ["111", "222"]
