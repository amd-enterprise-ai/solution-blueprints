# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Incident report generation: runs the agents and returns the report markdown."""

import logging
from typing import Any, List, Optional

import httpx
from smart_city.llm.agents import OrchestratorAgent, TraceStep
from smart_city.llm.embedder import Embedder
from smart_city.llm.vector_store import VectorStoreClient

logger = logging.getLogger(__name__)


class ReportGenerator:
    """Runs the orchestrator and returns the incident report it assembles.

    The investigator reads TimescaleDB and the SOP advisor reads the Milvus policy index.
    """

    def __init__(
        self,
        vllm_base_url: str,
        model_name: str,
        embedder: Optional[Embedder],
        vector_store: Optional[VectorStoreClient],
        db_pool: Optional[Any] = None,
        api_key: str = "",
    ) -> None:
        """Store the endpoint and data sources the agents use.

        Args:
            vllm_base_url: Base URL of the OpenAI-compatible API, with or without a trailing ``/v1``.
            model_name: Model id to request. Leave empty to use the first model the endpoint's
                ``/v1/models`` lists, read on first use.
            embedder: Embedder for policy retrieval.
            vector_store: Connected Milvus policy index.
            db_pool: asyncpg pool for the investigator's queries.
            api_key: Bearer token for hosted providers; empty for an endpoint without auth.
        """
        url = vllm_base_url.strip().rstrip("/")
        self._vllm_url = url[:-3] if url.endswith("/v1") else url
        self._model = model_name
        self._api_key = api_key
        self._embedder = embedder
        self._vector_store = vector_store
        self._db_pool = db_pool
        self.agent_trace: List[TraceStep] = []

    async def generate_incident_report(
        self,
        zone_id: str,
        hours: int = 24,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        on_trace_update: Optional[Any] = None,
        location_name: Optional[str] = None,
    ) -> str:
        """Generate the incident report for a zone and leave the agent trace on ``agent_trace``.

        Args:
            zone_id: Target zone identifier.
            hours: Lookback window, used when no date range is given.
            from_date: First day of the report window (ISO date, read as UTC).
            to_date: Last day of the report window, inclusive.
            on_trace_update: Called with the trace so far whenever a step is added.
            location_name: Human-readable location shown alongside the zone id.

        Returns:
            Report markdown from ``## INCIDENT REPORT`` to ``*End of Report*``.

        Raises:
            RuntimeError: An agent or a data source failed, so no report was produced.
        """
        orchestrator = OrchestratorAgent(
            vllm_url=self._vllm_url,
            model=await self._resolve_model(),
            api_key=self._api_key,
        )
        report_text, trace = await orchestrator.run(
            zone_id=zone_id,
            hours=hours,
            db_pool=self._db_pool,
            vector_store=self._vector_store,
            embedder=self._embedder,
            from_date=from_date,
            to_date=to_date,
            on_trace_update=on_trace_update,
            location_name=location_name,
        )
        self.agent_trace = trace
        return report_text

    async def _resolve_model(self) -> str:
        """Return the model id to send: the configured one, or the first the endpoint serves.

        The endpoint is asked for each report and not at startup. At startup the LLM is
        usually still loading its weights, and asking each time picks up a model that is
        replaced while the API keeps running.

        Raises:
            RuntimeError: If the endpoint reports no models.
        """
        if self._model:
            return self._model
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(f"{self._vllm_url}/v1/models", headers=headers)
            resp.raise_for_status()
            served = [m["id"] for m in resp.json().get("data", []) if m.get("id")]
        if not served:
            raise RuntimeError(f"LLM at {self._vllm_url} reports no served models.")
        logger.info("Using served model '%s' from %s.", served[0], self._vllm_url)
        return str(served[0])
