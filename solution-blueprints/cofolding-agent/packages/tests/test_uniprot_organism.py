# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""fetch_target_info: a free-text query that names no organism finds the human protein.

In a staging session ``fetch_target_info("BRD4")`` returned zebrafish BRD4
(BRD4_DANRE, F1R5H6), which has no useful PDB constructs, so the model
copied the full 1,444-residue sequence into its next call.  UniProt is
stubbed here: an unscoped search answers with the zebrafish entry, as it
did in staging.
"""

from __future__ import annotations

from typing import Any

import pytest
import requests
from reinvent4_mcp.tools import uniprot

HUMAN = {
    "primaryAccession": "O60885",
    "uniProtkbId": "BRD4_HUMAN",
    "proteinDescription": {"recommendedName": {"fullName": {"value": "Bromodomain-containing protein 4"}}},
    "genes": [{"geneName": {"value": "BRD4"}}],
    "organism": {"scientificName": "Homo sapiens"},
    "sequence": {"value": "MSAESGPGTRLRNLPVMGDGLETSQMSTTQAQAQPQPANAASTNPPPPETSNPNKPKRQ", "length": 59},
    "uniProtKBCrossReferences": [
        {"database": "PDB", "id": "3MXF", "properties": [{"key": "Method", "value": "X-ray"}]},
    ],
}

ZEBRAFISH = {
    "primaryAccession": "F1R5H6",
    "uniProtkbId": "BRD4_DANRE",
    "proteinDescription": {"recommendedName": {"fullName": {"value": "Bromodomain-containing protein 4"}}},
    "genes": [{"geneName": {"value": "brd4"}}],
    "organism": {"scientificName": "Danio rerio"},
    "sequence": {"value": "MGDGLDAVQMSGSSSSQGQPSSQAPSSFNPNPPETSNPTRPKRQTNQLQYLLKVVLKSLWK", "length": 60},
    "uniProtKBCrossReferences": [],
}


class _Response:
    def __init__(self, payload: Any, status: int = 200):
        self._payload = payload
        self.status_code = status

    def json(self) -> Any:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Server Error", response=self)


@pytest.fixture
def uniprot_search(monkeypatch):
    """Records the search queries; ``answer`` maps a query to the entries found."""
    state: dict[str, Any] = {"queries": []}

    def staging_answer(query: str) -> list[dict[str, Any]]:
        if "organism_id:9606" in query:
            return [HUMAN]
        if "organism_id:" in query:
            return []
        return [ZEBRAFISH]

    state["answer"] = staging_answer

    def get(url: str, params: dict[str, Any] | None = None, **kwargs: Any) -> _Response:
        if not url.endswith("/search"):
            return _Response({}, status=404)
        state["queries"].append(params["query"])
        answer = state["answer"](params["query"])
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return _Response({}, status=answer)
        return _Response({"results": answer})

    monkeypatch.setattr(uniprot.requests, "get", get)
    monkeypatch.setattr(uniprot.requests, "post", lambda url, **kw: _Response({"data": {"entries": []}}))
    return state


def test_a_query_without_an_organism_finds_the_human_protein(uniprot_search) -> None:
    info = uniprot.fetch_target_info("BRD4")

    assert (info["accession"], info["entry_name"]) == ("O60885", "BRD4_HUMAN")
    assert uniprot_search["queries"] == ["(gene:BRD4 OR gene_exact:BRD4) AND reviewed:true AND organism_id:9606"]


def test_all_organisms_are_searched_when_no_human_entry_matches(uniprot_search) -> None:
    uniprot_search["answer"] = lambda query: [] if "organism_id" in query else [ZEBRAFISH]

    info = uniprot.fetch_target_info("BRD4")

    assert info["accession"] == "F1R5H6"
    queries = uniprot_search["queries"]
    assert all("organism_id:9606" in q for q in queries[:3])
    assert queries[3] == "(gene:BRD4 OR gene_exact:BRD4) AND reviewed:true"


@pytest.mark.parametrize(
    "query,organism", [("BRD4 mouse", 10090), ("zebrafish brd4", 7955), ("BRD4 Homo sapiens", 9606)]
)
def test_a_named_organism_is_searched_alone(uniprot_search, query, organism) -> None:
    uniprot_search["answer"] = lambda q: []

    uniprot.fetch_target_info(query)

    queries = uniprot_search["queries"]
    assert len(queries) == 3
    assert all(q.endswith(f"organism_id:{organism}") for q in queries)


def test_a_missing_accession_is_searched_without_an_organism(uniprot_search) -> None:
    uniprot_search["answer"] = lambda q: []

    uniprot.fetch_target_info("Q9ZZZ9")

    assert uniprot_search["queries"] and not any("organism_id" in q for q in uniprot_search["queries"])


@pytest.mark.parametrize("failure", [503, requests.Timeout("read timed out")], ids=["http-error", "timeout"])
def test_a_failed_human_search_is_reported_and_all_organisms_are_not_searched(uniprot_search, failure) -> None:
    uniprot_search["answer"] = lambda q: failure if "organism_id:9606" in q else [ZEBRAFISH]

    info = uniprot.fetch_target_info("BRD4")

    assert "Could not reach UniProt" in info.get("error", ""), info
    assert uniprot_search["queries"] == ["(gene:BRD4 OR gene_exact:BRD4) AND reviewed:true AND organism_id:9606"]
