# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import main
from load_graph import CONCEPT_CUI_CONSTRAINT, ensure_schema
from neo4j.exceptions import DatabaseError


class _Result:
    def consume(self):
        return None


class _Session:
    def __init__(self, log, fail=False):
        self.log = log
        self.fail = fail

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, query, **params):
        if self.fail:
            raise DatabaseError("duplicate cuis")
        self.log.append(query)
        return _Result()


class _Driver:
    def __init__(self, log, fail=False):
        self.log = log
        self.fail = fail

    def session(self):
        return _Session(self.log, self.fail)

    def verify_connectivity(self):
        return None

    def close(self):
        return None


def test_ensure_schema_creates_unique_cui_constraint_idempotently():
    log = []
    ensure_schema(_Driver(log))
    assert log == [CONCEPT_CUI_CONSTRAINT]
    assert "IF NOT EXISTS" in CONCEPT_CUI_CONSTRAINT
    assert "REQUIRE c.cui IS UNIQUE" in CONCEPT_CUI_CONSTRAINT


def test_ensure_schema_tolerates_existing_duplicates():
    ensure_schema(_Driver([], fail=True))  # logs a warning, must not raise


def test_main_ensures_schema_even_when_graph_is_already_populated(monkeypatch):
    calls = []
    monkeypatch.setenv("NEO4J_URI", "bolt://neo4j:7687")
    monkeypatch.setenv("NEO4J_PASSWORD", "x" * 8)
    monkeypatch.setenv("UMLS_API_KEY", "k")
    monkeypatch.setenv("MEDCAT_MODEL_PACK_PATH", "")
    monkeypatch.setattr(main, "_ensure_schema", lambda *a: calls.append("schema"))
    monkeypatch.setattr(main, "_already_populated", lambda *a: calls.append("populated?") or True)
    assert main.main() == 0
    assert calls == ["schema", "populated?"]
