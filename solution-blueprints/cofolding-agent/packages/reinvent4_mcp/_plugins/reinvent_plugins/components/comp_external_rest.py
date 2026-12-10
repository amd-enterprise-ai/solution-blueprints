# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""ExternalRESTScorer -- REINVENT4 scoring plugin for external REST services.

Calls external FastAPI services (Boltz2, PoseBusters, ADMET, RetroDMTA,
interaction-profiler) via HTTP POST and converts responses into REINVENT4's
ComponentResults format. Follows the same plugin registration pattern as
comp_generic_rest.py and comp_external_process.py.

This module lives under a ``reinvent_plugins/components/`` namespace-package
layout (no ``__init__.py`` in ``reinvent_plugins/`` or ``components/``) so that
placing this directory's parent on ``sys.path`` makes REINVENT4's
``reinvent_plugins.components`` namespace scan discover it NATIVELY -- in every
process, including the RL job subprocess -- without any fragile runtime
``__path__.append()``.
"""

from __future__ import annotations

__all__ = ["ExternalRESTScorer"]

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Optional

import numpy as np
import requests
from pydantic import ConfigDict
from pydantic.dataclasses import dataclass
from reinvent_plugins.components.add_tag import add_tag
from reinvent_plugins.components.component_results import ComponentResults

logger = logging.getLogger("reinvent")

_CALL_LOG_DIR = Path("/data/reinvent4_mcp/logs")
_CALL_LOG_FILE = _CALL_LOG_DIR / "external_scoring.jsonl"


def _rejection_reason(service: str, status: int, data: Any) -> str:
    """A readable reason from an error response, e.g. a FastAPI 422 body."""
    detail: Any = data
    if isinstance(data, dict):
        detail = data.get("detail") or data.get("error") or data.get("_raw_text") or data
    if isinstance(detail, list):
        parts = []
        for item in detail:
            if isinstance(item, dict) and "msg" in item:
                loc = ".".join(str(p) for p in item.get("loc") or () if p != "body")
                parts.append(f"{loc}: {item['msg']}" if loc else str(item["msg"]))
            else:
                parts.append(str(item))
        detail = "; ".join(parts)
    return f"{service} rejected the request (HTTP {status}): {str(detail)[:500]}"


def _log_call(record: dict[str, Any]) -> None:
    """Append a JSON record to the external scoring log file."""
    try:
        _CALL_LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(_CALL_LOG_FILE, "a") as f:
            f.write(json.dumps(record, default=str) + "\n")
    except Exception:
        logger.debug("Failed to write call log", exc_info=True)


@add_tag("__parameters")
@dataclass(config=ConfigDict(extra="allow"))
class Parameters:
    """Parameters for the ExternalRESTScorer component.

    All fields are lists (one element per endpoint) per REINVENT4 convention.
    Single-endpoint usage: each list has exactly one element.

    Service-specific params (recycling_steps, diffusion_samples, etc.) from
    the TTP's ``service_params`` are flattened into the endpoint params by the
    mapper and accepted here via ``extra="allow"``.
    """

    service_url: List[str]
    service: List[str]
    protein_sequence: List[Optional[str]] = None
    msa_path: List[Optional[str]] = None
    protein_pdb_path: List[Optional[str]] = None
    depends_on: List[Optional[str]] = None
    component_name: List[Optional[str]] = None
    affinity_mode: List[str] = None
    failure_score: List[Optional[float]] = None


@add_tag("__component")
class ExternalRESTScorer:
    """Score molecules by calling an external REST service.

    POSTs ``{smiles, params}`` to the configured ``service_url`` and
    converts the JSON response into ``ComponentResults``.  On any failure
    (network, timeout, HTTP error), returns all-NaN scores so the RL loop
    can continue with adjusted aggregation weights.
    """

    _INTERNAL_PARAMS = frozenset(
        {
            "service_url",
            "service",
            "depends_on",
            "component_name",
            "failure_score",
        }
    )
    _artifact_registry: dict[str, dict] = {}

    def __init__(self, params: Parameters):
        self.service_url = params.service_url[0]
        self.service = params.service[0]
        self.timeout = 1800

        depends_on_list = getattr(params, "depends_on", None)
        self.depends_on = depends_on_list[0] if isinstance(depends_on_list, list) and depends_on_list else None

        failure_score_list = getattr(params, "failure_score", None)
        self.failure_score = (
            failure_score_list[0] if isinstance(failure_score_list, list) and failure_score_list else None
        )

        component_name_list = getattr(params, "component_name", None)
        self.component_name = (
            component_name_list[0] if isinstance(component_name_list, list) and component_name_list else None
        )

        self.request_params: dict = {}
        for key, values in vars(params).items():
            if key in self._INTERNAL_PARAMS or key.startswith("_"):
                continue
            if isinstance(values, list) and values:
                val = values[0]
                if val is not None:
                    self.request_params[key] = val

        extra = getattr(params, "__pydantic_extra__", None) or {}
        for key, values in extra.items():
            if key in self._INTERNAL_PARAMS or key.startswith("_"):
                continue
            if isinstance(values, list) and values:
                val = values[0]
            else:
                val = values
            if val is not None:
                self.request_params[key] = val

        self.last_artifacts: dict | None = None

        # REINVENT4 only logs the component class, so a TTP with several
        # external objectives produces a run of identical "Creating scoring
        # component ExternalRESTScorer" lines. Announce which one this is.
        logger.info(
            "ExternalRESTScorer[%s] -> service=%s url=%s%s%s",
            self.component_name or "unnamed",
            self.service,
            self.service_url,
            f" depends_on={self.depends_on}" if self.depends_on else "",
            self._selector_summary(),
        )

    def _selector_summary(self) -> str:
        """Render the params that decide what this instance measures.

        Two ADMET objectives differ only by ``endpoint``, so the selector is
        the only thing that makes the log line identifying.
        """
        selectors = [
            f"{key}={self.request_params[key]}"
            for key in ("endpoint", "target", "interaction_type", "affinity_mode", "mode")
            if key in self.request_params
        ]
        return f" [{', '.join(selectors)}]" if selectors else ""

    def __call__(self, smilies: List[str]) -> ComponentResults:
        # Clear own registry entry so stale artifacts are not consumed
        # by downstream components if this call fails.
        if self.component_name:
            type(self)._artifact_registry.pop(self.component_name, None)

        # Inject artifacts from upstream component (pipeline dependency).
        # This handles the RL optimisation path where PipelineAwareScorer
        # is not available; in the score_molecules path the wrapper may
        # have already set these, which is fine -- same values.
        if self.depends_on:
            # Clear any previously injected per-call artifacts so we never reuse stale structures.
            self.request_params.pop("structure_paths", None)
            # Only clear protein_pdb_path if we didn't get an explicit one from the user/config.
            if not hasattr(self, "_protein_pdb_path_explicit"):
                self._protein_pdb_path_explicit = "protein_pdb_path" in self.request_params
            if not self._protein_pdb_path_explicit:
                self.request_params.pop("protein_pdb_path", None)

            upstream_artifacts = type(self)._artifact_registry.get(self.depends_on)
            if upstream_artifacts:
                structures = upstream_artifacts.get("structures") or []
                valid = [s for s in structures if s]
                if valid:
                    # Send the FULL, index-aligned list (None for molecules whose
                    # upstream structure failed) -- NOT a compacted 'valid' list.
                    # Downstream services pair structure_paths[i] with smiles[i]:
                    # PoseBusters enforces len(structure_paths) == len(smiles) and
                    # interaction-profiler indexes structs[i], so dropping the None
                    # holes silently misassigns poses (or 400s) on partial failures.
                    self.request_params["structure_paths"] = list(structures)
                    if "protein_pdb_path" not in self.request_params:
                        self.request_params["protein_pdb_path"] = valid[0]
                    logger.info(
                        "Injected %d/%d structure paths from '%s' into %s",
                        len(valid),
                        len(structures),
                        self.depends_on,
                        self.service,
                    )
                else:
                    logger.warning(
                        "%s depends on '%s' but upstream returned no structure artifacts",
                        self.service,
                        self.depends_on,
                    )
            else:
                logger.warning(
                    "%s depends on '%s' but no upstream artifacts found",
                    self.service,
                    self.depends_on,
                )

        payload = {"smiles": smilies, "params": self.request_params}
        logger.info(
            "Calling %s at %s with %d SMILES, params keys: %s",
            self.service,
            self.service_url,
            len(smilies),
            list(self.request_params.keys()),
        )

        record: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "service": self.service,
            "url": self.service_url,
            "request": payload,
        }

        reason: Optional[str] = None
        t0 = time.monotonic()
        try:
            response = requests.post(
                self.service_url,
                json=payload,
                timeout=self.timeout,
            )
            elapsed = time.monotonic() - t0
            record["status_code"] = response.status_code
            record["elapsed_seconds"] = round(elapsed, 2)

            try:
                data = response.json()
            except Exception:
                data = {"_raw_text": response.text[:2000]}

            record["response"] = data

            if not response.ok:
                logger.error(
                    "%s returned %d: %s",
                    self.service,
                    response.status_code,
                    response.text[:500],
                )
                record["error"] = f"HTTP {response.status_code}"
                reason = _rejection_reason(self.service, response.status_code, data)
                raise RuntimeError(reason)

        except Exception as exc:
            elapsed = time.monotonic() - t0
            record.setdefault("elapsed_seconds", round(elapsed, 2))
            record.setdefault("error", "request_failed")
            _log_call(record)
            reason = reason or f"{self.service} request failed: {str(exc)[:500]}"

            logger.exception("External service %s at %s failed", self.service, self.service_url)
            fill = self.failure_score if self.failure_score is not None else np.nan
            scores = np.full(len(smilies), fill, dtype=float)
            # Every molecule carries the reason, so a missing score is explained.
            return ComponentResults(scores=[scores], metadata={"error": [reason] * len(smilies)})

        _miss = self.failure_score if self.failure_score is not None else np.nan
        raw_scores = data.get("scores", [])
        scores = np.array(
            [s if s is not None else _miss for s in raw_scores],
            dtype=float,
        )

        self.last_artifacts = data.get("artifacts")
        if self.last_artifacts:
            if self.component_name:
                type(self)._artifact_registry[self.component_name] = self.last_artifacts
            structures = self.last_artifacts.get("structures", [])
            logger.info(
                "%s returned %d scores, %d structure artifacts",
                self.service,
                len(raw_scores),
                len(structures),
            )

        _log_call(record)

        # REINVENT's ComponentResults expects every metadata value to be a
        # per-molecule list (it does zip(*metadata.values())). Services also
        # return scalar context (endpoint, target, window, unit, cut_date);
        # keep only list-valued entries of the right length so a scalar (e.g.
        # window=11) can't raise "'int' object is not iterable" and abort the
        # whole RL scoring pipeline.
        metadata = data.get("metadata")
        if isinstance(metadata, dict):
            n = len(scores)
            metadata = {k: v for k, v in metadata.items() if isinstance(v, list) and len(v) == n} or None
        else:
            metadata = None
        # Structure producers (Boltz) return one path per molecule, in input
        # order; carried as metadata, the path stays with its molecule.
        structures = (self.last_artifacts or {}).get("structures")
        if isinstance(structures, list) and len(structures) == len(scores):
            metadata = {**(metadata or {}), "structure_path": structures}
        return ComponentResults(scores=[scores], metadata=metadata)
