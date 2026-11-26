# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Extracts a filtered concept allow-list directly from MedCAT's Concept Database (CDB) —
not through the medcat-service REST API, which has no bulk-export endpoint.

Reading the CDB directly guarantees the resulting CUIs are exactly the ones the live
MedCAT service will emit at runtime, which is the whole point: the graph's join-key
(cui) must match what the pipeline actually produces, or 2-hop traversal starting from
a pipeline-extracted entity silently matches nothing.

Per the medcat 2.8.6 source (medcat/cdb/cdb.py, medcat/cdb/concepts.py), the CDB has NO relationship/hierarchy data at all (no cui2parents, no cui2children, no
SNOMED-style predicates) — only names, context vectors, training counts, and type
classifications, bundled per-CUI into a single `cui2info: dict[str, CUIInfo]` (CUIInfo is
a TypedDict with preferred_name/names/type_ids/count_train, among other fields). This
differs from medcat 1.x's four-parallel-dicts layout (cui2preferred_name,
cui2type_ids, cui2count_train, cui2names) -- v1 cannot read the v2-format model packs this
project downloads (their internal layout is a cdb/ directory with .schema.json/
.serialised_by markers, not a flat cdb.dat file), so v2's API shape is what this module
targets. Relationship edges come from a separate SNOMED CT release (see load_graph.py).

In the v2_Snomed2025_MIMIC_IV pack (as inspect_type_ids() shows), type_ids are NOT UMLS
TUIs. They're opaque numeric hashes
assigned at model-build time, resolved to real SNOMED semantic-tag names ("disorder",
"finding", "procedure", "body structure", "organism", "substance", "morphologic
abnormality", ...) via cdb.addl_info['type_id2name']. Since these hashes are specific to
how this particular model was built, they are NOT assumed stable across the other
SNOMED-based MEDCAT_MODEL options this project supports (snomed_int, snomed_uk also
build from SNOMED via the same medcat tooling, but a different build run can hash type_ids
differently) -- only the human-readable name is portable. So filtering here is done by
name, resolved to this CDB's actual type_id values at call time via
_resolve_semantic_type_ids(), not by hardcoding numeric ids. This does NOT apply to
UMLS-based models (umls_small/umls_full), which use literal TUIs -- switching to one of
those needs DEFAULT_SEMANTIC_TYPE_NAMES revisited, not just a re-run.
"""

from __future__ import annotations

import logging
import os
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Set

logger = logging.getLogger(__name__)

# Real SNOMED semantic-tag names, as found in the model pack's type_id2name map (see
# inspect_type_ids() log output). SNOMED doesn't split these as finely as UMLS TUIs do --
# e.g. disease/pathologic-function/injury all fold into the single "disorder" tag, and
# sign-vs-symptom-vs-finding all fold into "finding" -- so this set is intentionally
# shorter than an equivalent UMLS TUI list.

# Core diagnostic-reasoning scope: what DDx traversal actually starts/ends at.
CORE_SEMANTIC_TYPE_NAMES = {
    "disorder",  # disease, syndrome, injury, pathologic function
    "finding",  # sign, symptom, finding
    "procedure",  # diagnostic and therapeutic procedures
}

# Destination-only scope: load_graph.py requires BOTH endpoints of a relationship to be
# in the concept allow-list, but finding_site/causative_agent/associated_morphology point
# at concept types outside CORE_SEMANTIC_TYPE_NAMES (body structures, organisms/
# substances, morphologic abnormalities). Without these, those three relationship types
# load ~0 edges even though CORE_SEMANTIC_TYPE_NAMES concepts exist on the source side.
DESTINATION_SEMANTIC_TYPE_NAMES = {
    "body structure",  # finding_site
    "organism",  # causative_agent
    "substance",  # causative_agent
    "morphologic abnormality",  # associated_morphology
    "qualifier value",  # pathological_process, clinical_course, severity
}

DEFAULT_SEMANTIC_TYPE_NAMES = CORE_SEMANTIC_TYPE_NAMES | DESTINATION_SEMANTIC_TYPE_NAMES

DEFAULT_MIN_TRAINING_COUNT = 2

# Hard ceiling so graph size stays predictable regardless of which MedCAT model is
# configured (umls_small/umls_full/snomed_int/snomed_uk/snomed_mimic can have very
# different cui2count_train distributions for the same threshold). Set to 0 to disable
# the cap when later scaling toward the full vocabulary.
DEFAULT_MAX_CONCEPTS = 75000


@dataclass
class ConceptRecord:
    cui: str
    preferred_name: str
    type_ids: List[str]
    synonyms: List[str]
    training_count: int


def inspect_type_ids(cdb, sample_size: int = 30) -> Counter:
    """
    Diagnostic helper: tallies the actual type_id values present in the CDB and
    resolves them to human-readable names via cdb.addl_info['type_id2name'] (the same
    lookup medcat's own relation-extraction code uses to turn type_ids into readable
    labels). This SNOMED-built model pack's type_ids are NOT UMLS TUIs ("T047" etc.)
    -- they're some other numeric scheme -- so resolving real names here is required,
    not optional, to pick a correct DEFAULT_SEMANTIC_TYPES filter.
    """
    counts: Counter = Counter()
    for info in cdb.cui2info.values():
        counts.update(info["type_ids"])
    id2name = cdb.addl_info.get("type_id2name", {})
    named = [(type_id, id2name.get(type_id, "<unknown>"), n) for type_id, n in counts.most_common(sample_size)]
    logger.info("[Concepts] Observed type_id distribution (top %d, id/name/count): %s", sample_size, named)
    return counts


def _resolve_semantic_type_ids(cdb, semantic_type_names: Set[str]) -> Set[str]:
    """
    Resolves human-readable semantic type names to this CDB's actual type_id values via
    cdb.addl_info['type_id2name']. Done at call time against the real CDB rather than
    hardcoded, since SNOMED-built CDBs assign type_ids as opaque per-build hashes (see
    the module docstring) -- the name is the only portable part.
    """
    id2name = cdb.addl_info.get("type_id2name", {})
    name2id = {name: type_id for type_id, name in id2name.items()}
    resolved = set()
    for name in semantic_type_names:
        if name in name2id:
            resolved.add(name2id[name])
        else:
            logger.warning(
                "[Concepts] Semantic type name %r not found in this CDB's type_id2name map -- skipping it.", name
            )
    return resolved


def extract_concepts(
    cdb,
    semantic_type_names: Set[str] = None,
    min_training_count: int = None,
    max_concepts: int = None,
) -> Dict[str, ConceptRecord]:
    """
    Filters the CDB down to a concept allow-list by semantic type + training frequency,
    then caps the result to max_concepts (keeping the most training-frequent concepts).

    The frequency threshold is the scaling knob: lower it (or pass min_training_count=0)
    to grow toward the full vocabulary later without changing this function at all.
    max_concepts=0 disables the cap for the same reason.
    """
    semantic_type_names = semantic_type_names or DEFAULT_SEMANTIC_TYPE_NAMES
    semantic_types = _resolve_semantic_type_ids(cdb, semantic_type_names)
    if min_training_count is None:
        min_training_count = int(os.environ.get("KG_MIN_TRAINING_COUNT", DEFAULT_MIN_TRAINING_COUNT))
    if max_concepts is None:
        max_concepts = int(os.environ.get("KG_MAX_CONCEPTS", DEFAULT_MAX_CONCEPTS))

    concepts: Dict[str, ConceptRecord] = {}
    for cui, info in cdb.cui2info.items():
        type_ids = info["type_ids"]
        if not (set(type_ids) & semantic_types):
            continue
        count = info["count_train"]
        if count < min_training_count:
            continue

        names = info["names"]
        preferred = info["preferred_name"] or (next(iter(names)) if names else cui)

        concepts[cui] = ConceptRecord(
            cui=cui,
            preferred_name=preferred,
            type_ids=list(type_ids),
            synonyms=sorted(n for n in names if n != preferred),
            training_count=count,
        )

    logger.info(
        "[Concepts] %d concepts survived filtering (semantic_type_names=%s -> resolved_ids=%s, "
        "min_training_count=%d) out of %d total CUIs in CDB",
        len(concepts),
        sorted(semantic_type_names),
        sorted(semantic_types),
        min_training_count,
        len(cdb.cui2info),
    )

    if max_concepts and len(concepts) > max_concepts:
        ranked = sorted(concepts.values(), key=lambda c: c.training_count, reverse=True)
        kept, dropped = ranked[:max_concepts], ranked[max_concepts:]
        logger.warning(
            "[Concepts] %d concepts exceeded KG_MAX_CONCEPTS=%d — keeping the %d most "
            "training-frequent (training_count >= %d), dropping %d (highest dropped "
            "training_count: %d)",
            len(concepts),
            max_concepts,
            len(kept),
            kept[-1].training_count,
            len(dropped),
            dropped[0].training_count,
        )
        concepts = {c.cui: c for c in kept}

    return concepts


def load_cdb(model_pack_path: Path):
    """
    Loads just the CDB out of a full MedCAT model pack (.zip) via CAT.load_cdb().
    In medcat 2.8.6 this classmethod unzips the pack
    (caching by folder existence, same as the full CAT.load_model_pack()) and then
    reads only the cdb/ subfolder, without instantiating vocab/spacy/meta_cat/rel_cat.
    Those aren't needed here (we only read concept data) and medcat.cat's top-level
    imports no longer pull in transformers/torch/spacy unconditionally in v2 the way
    v1.13.0 did, so this also avoids that entire dependency surface.

    CAT.load_cdb() unzips the pack into a sibling folder next to the .zip itself, but
    this service's model_pack_path lives on the medcat pod's volume, mounted read-only
    here, so the pack is copied to a writable path first rather than loosening that
    mount's read-only protection.
    """
    import shutil
    import tempfile

    from medcat.cat import CAT

    writable_path = Path(tempfile.gettempdir()) / model_pack_path.name
    if not writable_path.exists():
        logger.info("[Concepts] Copying model pack to writable path %s", writable_path)
        shutil.copy2(model_pack_path, writable_path)

    logger.info("[Concepts] Loading MedCAT CDB from %s", writable_path)
    return CAT.load_cdb(str(writable_path))
