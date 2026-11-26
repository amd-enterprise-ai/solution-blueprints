# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import csv
import io
import zipfile

from load_graph import INFERRED_CHARACTERISTIC_TYPE, RELATIONSHIP_TYPES, iter_filtered_relationships

RF2_HEADER = [
    "id",
    "effectiveTime",
    "active",
    "moduleId",
    "sourceId",
    "destinationId",
    "relationshipGroup",
    "typeId",
    "characteristicTypeId",
    "modifierId",
]


def _write_rf2_zip(tmp_path, rows):
    """Builds a synthetic SNOMED RF2 relationship-snapshot zip -- same structure
    real SNOMED CT releases ship, just with a handful of made-up rows instead of
    millions of real ones."""
    zip_path = tmp_path / "snomed.zip"
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter="\t")
    writer.writerow(RF2_HEADER)
    for row in rows:
        writer.writerow(row)
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("Snapshot/Terminology/sct2_Relationship_Snapshot_INT_20250101.txt", buf.getvalue())
    return zip_path


def test_relationship_types_registered():
    assert RELATIONSHIP_TYPES["370135005"] == "PATHOLOGICAL_PROCESS"
    assert RELATIONSHIP_TYPES["263502005"] == "CLINICAL_COURSE"
    assert RELATIONSHIP_TYPES["246112005"] == "SEVERITY"
    assert len(RELATIONSHIP_TYPES) == 9


def test_pathological_process_relationship_is_loaded(tmp_path):
    concept_cuis = {"C1", "C2"}
    rows = [["1", "20250101", "1", "900000", "C1", "C2", "0", "370135005", INFERRED_CHARACTERISTIC_TYPE, "900000"]]
    zip_path = _write_rf2_zip(tmp_path, rows)

    result = list(iter_filtered_relationships(zip_path, concept_cuis))

    assert result == [("C1", "PATHOLOGICAL_PROCESS", "C2")]


def test_relationship_requires_both_endpoints_in_allowlist(tmp_path):
    # Every relationship type, CLINICAL_COURSE included, follows the "both endpoints
    # must be in the concept allow-list" rule.
    concept_cuis = {"C1"}  # C2 deliberately missing
    rows = [["1", "20250101", "1", "900000", "C1", "C2", "0", "263502005", INFERRED_CHARACTERISTIC_TYPE, "900000"]]
    zip_path = _write_rf2_zip(tmp_path, rows)

    result = list(iter_filtered_relationships(zip_path, concept_cuis))

    assert result == []
