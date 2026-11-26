# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Parses the SNOMED CT RF2 relationship release and loads a filtered graph into Neo4j:
concept nodes from the MedCAT-derived allow-list (extract_concepts.py), relationship
edges from SNOMED CT itself (MedCAT's CDB has no relationship data at all).

RF2 relationship file column order (per SNOMED International's release file
specification):
    id, effectiveTime, active, moduleId, sourceId, destinationId, relationshipGroup,
    typeId, characteristicTypeId, modifierId

We use sct2_Relationship_Snapshot_*.txt (the standard "Relationship" file, not
"StatedRelationship") and filter to:
  - active == "1"
  - characteristicTypeId == INFERRED_CHARACTERISTIC_TYPE (900000000000011006) -- the
    fully-classified, computable view. (900000000000010007 "Stated relationship" is
    only the minimal authoring set, not what we want for traversal.)
  - typeId in RELATIONSHIP_TYPES
  - both sourceId and destinationId present in the concept allow-list

At the scale a frequency-filtered concept subset implies (at most kgPopulate.maxConcepts nodes), a
plain neo4j-driver batched UNWIND/MERGE is used rather than APOC bulk-import, which is
built for million-row imports, not this.
"""

from __future__ import annotations

import csv
import logging
import zipfile
from pathlib import Path
from typing import Dict, Iterator, List, Tuple

from extract_concepts import ConceptRecord
from neo4j import GraphDatabase
from neo4j.exceptions import DatabaseError

logger = logging.getLogger(__name__)

INFERRED_CHARACTERISTIC_TYPE = "900000000000011006"

# SNOMED concept ID -> Neo4j relationship type name.
RELATIONSHIP_TYPES: Dict[str, str] = {
    "116680003": "IS_A",
    "47429007": "ASSOCIATED_WITH",
    "42752001": "DUE_TO",
    "246075003": "CAUSATIVE_AGENT",
    "363698007": "FINDING_SITE",
    "116676008": "ASSOCIATED_MORPHOLOGY",
    "370135005": "PATHOLOGICAL_PROCESS",
    "263502005": "CLINICAL_COURSE",
    "246112005": "SEVERITY",
}

BATCH_SIZE = 2000

# Uniqueness constraint on the property every load MERGEs on and every orchestrator lookup
# matches on -- it also creates the backing index, so neither does a full label scan.
CONCEPT_CUI_CONSTRAINT = "CREATE CONSTRAINT concept_cui IF NOT EXISTS FOR (c:Concept) REQUIRE c.cui IS UNIQUE"


def _find_relationship_member(zf: zipfile.ZipFile) -> str:
    """Locates sct2_Relationship_Snapshot_*.txt inside the release zip (its exact name
    includes an edition code and date that vary per release, so we glob for it)."""
    candidates = [n for n in zf.namelist() if "sct2_Relationship_Snapshot" in n and n.endswith(".txt")]
    if not candidates:
        raise FileNotFoundError(f"No sct2_Relationship_Snapshot_*.txt found inside {zf.filename}")
    if len(candidates) > 1:
        logger.warning("[Graph] Multiple relationship snapshot files found, using the first: %s", candidates)
    return candidates[0]


def iter_filtered_relationships(zip_path: Path, concept_cuis: set) -> Iterator[Tuple[str, str, str]]:
    """
    Streams the relationship file row by row (never loads it fully into memory --
    full SNOMED relationship files run to millions of rows even once our concept set
    is small). Yields (source_cui, rel_type_name, destination_cui) tuples.
    """
    with zipfile.ZipFile(zip_path) as zf:
        member_name = _find_relationship_member(zf)
        with zf.open(member_name) as raw:
            text = (line.decode("utf-8") for line in raw)
            reader = csv.DictReader(text, delimiter="\t")
            kept = 0
            seen = 0
            for row in reader:
                seen += 1
                if row["active"] != "1":
                    continue
                if row["characteristicTypeId"] != INFERRED_CHARACTERISTIC_TYPE:
                    continue
                rel_type = RELATIONSHIP_TYPES.get(row["typeId"])
                if rel_type is None:
                    continue
                src, dst = row["sourceId"], row["destinationId"]
                if src not in concept_cuis or dst not in concept_cuis:
                    continue
                kept += 1
                yield src, rel_type, dst
            logger.info("[Graph] Relationship file: %d rows scanned, %d kept after filtering", seen, kept)


def _batched(iterable, size):
    batch = []
    for item in iterable:
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def ensure_schema(driver) -> None:
    """Creates the :Concept(cui) constraint. Idempotent (IF NOT EXISTS), so it is safe on
    every run, including against an already-populated graph.

    A graph that already holds duplicate cuis cannot take the constraint; that is logged
    rather than fatal, since the constraint is a performance safeguard and the graph still
    answers queries correctly without it.
    """
    try:
        with driver.session() as session:
            session.run(CONCEPT_CUI_CONSTRAINT).consume()
        logger.info("[Graph] Ensured :Concept(cui) uniqueness constraint")
    except DatabaseError as exc:
        logger.warning("[Graph] Could not create the :Concept(cui) constraint (%s) -- continuing without it", exc)


def load_concepts(driver, concepts: Dict[str, ConceptRecord]) -> None:
    rows = [
        {
            "cui": c.cui,
            "preferred_name": c.preferred_name,
            "type_ids": c.type_ids,
            "synonyms": c.synonyms,
            "training_count": c.training_count,
        }
        for c in concepts.values()
    ]
    with driver.session() as session:
        for batch in _batched(rows, BATCH_SIZE):
            session.run(
                """
                UNWIND $rows AS row
                MERGE (c:Concept {cui: row.cui})
                SET c.preferred_name = row.preferred_name,
                    c.type_ids = row.type_ids,
                    c.synonyms = row.synonyms,
                    c.training_count = row.training_count
                """,
                rows=batch,
            )
    logger.info("[Graph] Loaded %d concept nodes", len(rows))


def load_relationships(driver, zip_path: Path, concept_cuis: set) -> int:
    total = 0
    with driver.session() as session:
        for batch in _batched(iter_filtered_relationships(zip_path, concept_cuis), BATCH_SIZE):
            by_type: Dict[str, List[dict]] = {}
            for src, rel_type, dst in batch:
                by_type.setdefault(rel_type, []).append({"src": src, "dst": dst})
            for rel_type, rows in by_type.items():
                # Relationship type can't be parameterized in Cypher -- rel_type is
                # drawn only from our own fixed RELATIONSHIP_TYPES map, never from
                # user/file-controlled input, so this is not a query-injection risk.
                session.run(
                    f"""
                    UNWIND $rows AS row
                    MATCH (a:Concept {{cui: row.src}})
                    MATCH (b:Concept {{cui: row.dst}})
                    MERGE (a)-[:{rel_type}]->(b)
                    """,
                    rows=rows,
                )
            total += len(batch)
    logger.info("[Graph] Loaded %d relationship edges", total)
    return total


def load_graph(
    neo4j_uri: str, neo4j_user: str, neo4j_password: str, zip_path: Path, concepts: Dict[str, ConceptRecord]
) -> int:
    driver = GraphDatabase.driver(neo4j_uri, auth=(neo4j_user, neo4j_password))
    try:
        driver.verify_connectivity()
        ensure_schema(driver)  # before loading, so the MERGEs below use the index
        load_concepts(driver, concepts)
        return load_relationships(driver, zip_path, set(concepts.keys()))
    finally:
        driver.close()
