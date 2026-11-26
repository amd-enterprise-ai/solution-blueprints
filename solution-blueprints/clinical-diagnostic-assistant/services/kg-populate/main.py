# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Entry point: populates Neo4j with a curated SNOMED CT concept + relationship graph,
entirely automatically -- no manually-staged data. Run once on first startup (see
`docker compose run --rm kg-populate` / the Helm Job this ships as).

Idempotent at the graph level (checked first, before touching either data source):
if the :Meta sentinel node already exists, the whole pipeline is skipped, including
the downloads -- re-running this after a successful population is a fast no-op, not
a repeat of a multi-minute download+parse+load cycle.
"""

from __future__ import annotations

import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from download_snomed import SnomedDownloadError, download_snomed
from extract_concepts import extract_concepts, inspect_type_ids, load_cdb
from load_graph import ensure_schema, load_graph
from neo4j import GraphDatabase

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(message)s")
logger = logging.getLogger(__name__)

GRAPH_VERSION = "3"  # bump to force a rebuild on next run (delete the :Meta node, or just bump this)


def _ensure_schema(neo4j_uri: str, neo4j_user: str, neo4j_password: str) -> None:
    driver = GraphDatabase.driver(neo4j_uri, auth=(neo4j_user, neo4j_password))
    try:
        driver.verify_connectivity()
        ensure_schema(driver)
    finally:
        driver.close()


def _already_populated(neo4j_uri: str, neo4j_user: str, neo4j_password: str) -> bool:
    driver = GraphDatabase.driver(neo4j_uri, auth=(neo4j_user, neo4j_password))
    try:
        driver.verify_connectivity()
        with driver.session() as session:
            result = session.run("MATCH (m:Meta {graph_version: $v}) RETURN m LIMIT 1", v=GRAPH_VERSION)
            return result.single() is not None
    finally:
        driver.close()


def _write_sentinel(
    neo4j_uri: str, neo4j_user: str, neo4j_password: str, concept_count: int, relationship_count: int
) -> None:
    driver = GraphDatabase.driver(neo4j_uri, auth=(neo4j_user, neo4j_password))
    try:
        with driver.session() as session:
            session.run(
                """
                MERGE (m:Meta {graph_version: $v})
                SET m.populated_at = $ts, m.concept_count = $cc, m.relationship_count = $rc
                """,
                v=GRAPH_VERSION,
                ts=datetime.now(timezone.utc).isoformat(),
                cc=concept_count,
                rc=relationship_count,
            )
    finally:
        driver.close()


def main() -> int:
    neo4j_uri = os.environ["NEO4J_URI"]
    neo4j_user = os.environ.get("NEO4J_USERNAME", "neo4j")
    neo4j_password = os.environ["NEO4J_PASSWORD"]
    umls_api_key = os.environ["UMLS_API_KEY"]
    model_pack_path_str = os.environ["MEDCAT_MODEL_PACK_PATH"]
    snomed_dir = Path(os.environ.get("SNOMED_RELEASE_DIR", "/artifacts/snomed_release"))

    # Before the already-populated early return, so an existing graph gets the constraint too.
    _ensure_schema(neo4j_uri, neo4j_user, neo4j_password)

    logger.info("[Main] Checking whether the graph is already populated (graph_version=%s)...", GRAPH_VERSION)
    if _already_populated(neo4j_uri, neo4j_user, neo4j_password):
        logger.info("[Main] Graph already populated — nothing to do.")
        return 0

    # Path("").exists() resolves to the cwd and is True, so an unset/empty env var
    # would silently defeat this guard if checked only via Path.exists().
    model_pack_path = Path(model_pack_path_str) if model_pack_path_str else None
    if model_pack_path is None or not model_pack_path.exists():
        logger.error(
            "[Main] MedCAT model pack not found at %r — has scripts/download_medcat_model.sh run yet?",
            model_pack_path_str,
        )
        return 1

    try:
        snomed_zip = download_snomed(snomed_dir, umls_api_key)
    except SnomedDownloadError as exc:
        logger.error("[Main] SNOMED download failed: %s", exc)
        return 1

    cdb = load_cdb(model_pack_path)
    inspect_type_ids(cdb)  # logs the real type_id distribution, for checking DEFAULT_SEMANTIC_TYPES against it
    concepts = extract_concepts(cdb)
    if not concepts:
        logger.error(
            "[Main] No concepts survived filtering — check KG_MIN_TRAINING_COUNT and the semantic-type list against the logged type_id distribution above."
        )
        return 1

    relationship_count = load_graph(neo4j_uri, neo4j_user, neo4j_password, snomed_zip, concepts)
    _write_sentinel(neo4j_uri, neo4j_user, neo4j_password, len(concepts), relationship_count)

    logger.info("[Main] Done: %d concepts, %d relationships.", len(concepts), relationship_count)
    return 0


if __name__ == "__main__":
    sys.exit(main())
