# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from extract_concepts import (
    DEFAULT_MAX_CONCEPTS,
    DEFAULT_MIN_TRAINING_COUNT,
    DESTINATION_SEMANTIC_TYPE_NAMES,
    extract_concepts,
)


class FakeCDB:
    """Minimal stand-in for a real medcat CDB -- only the two attributes
    extract_concepts() actually reads (cui2info, addl_info)."""

    def __init__(self, cui2info, type_id2name):
        self.cui2info = cui2info
        self.addl_info = {"type_id2name": type_id2name}


def test_default_min_training_count():
    assert DEFAULT_MIN_TRAINING_COUNT == 2


def test_default_max_concepts():
    assert DEFAULT_MAX_CONCEPTS == 75000


def test_qualifier_value_in_destination_semantic_types():
    assert "qualifier value" in DESTINATION_SEMANTIC_TYPE_NAMES


def test_extract_concepts_respects_explicit_threshold():
    # Proves the *behavior* an explicit threshold override enables: a concept seen only
    # once in training is excluded, but one seen twice is included -- the filtering
    # logic itself honors whatever threshold it's given (default or not).
    type_id2name = {"T1": "disorder"}
    cdb = FakeCDB(
        cui2info={
            "C1": {"type_ids": ["T1"], "count_train": 1, "names": {"Foo"}, "preferred_name": "Foo"},
            "C2": {"type_ids": ["T1"], "count_train": 2, "names": {"Bar"}, "preferred_name": "Bar"},
            "C3": {"type_ids": ["T1"], "count_train": 15, "names": {"Baz"}, "preferred_name": "Baz"},
        },
        type_id2name=type_id2name,
    )

    concepts = extract_concepts(cdb, semantic_type_names={"disorder"}, min_training_count=2, max_concepts=0)

    assert set(concepts.keys()) == {"C2", "C3"}


def test_extract_concepts_uses_default_threshold_when_not_overridden(monkeypatch):
    # Unlike the test above, this omits min_training_count entirely -- exercising the
    # actual default-wiring path (extract_concepts() falling back to
    # KG_MIN_TRAINING_COUNT or DEFAULT_MIN_TRAINING_COUNT) rather than an explicit
    # override. Without this, nothing in the suite would catch DEFAULT_MIN_TRAINING_COUNT
    # silently failing to reach the real filtering logic at runtime.
    monkeypatch.delenv("KG_MIN_TRAINING_COUNT", raising=False)
    type_id2name = {"T1": "disorder"}
    cdb = FakeCDB(
        cui2info={
            "C1": {"type_ids": ["T1"], "count_train": 1, "names": {"Foo"}, "preferred_name": "Foo"},
            "C2": {"type_ids": ["T1"], "count_train": 2, "names": {"Bar"}, "preferred_name": "Bar"},
        },
        type_id2name=type_id2name,
    )

    concepts = extract_concepts(cdb, semantic_type_names={"disorder"}, max_concepts=0)

    assert set(concepts.keys()) == {"C2"}
