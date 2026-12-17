# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Incident data investigator agent."""

from smart_city.llm.agents.base import GaiaBaseAgent, tool

_INVESTIGATOR_PROMPT = """\
You are InvestigatorAgent for a smart city operations center.

Goal:
- Gather incident evidence for the target zone and time window.
- Use the tools to retrieve alerts, density trends and recurring patterns.
- Produce a concise, compliance-ready evidence summary from retrieved data only.

Rules:
- Query the zone_id given in the request exactly; do not substitute a zone name.
- Take counts, severity and the latest timestamp from the "totals" object that get_zone_alerts returns.
- Do not invent counts, times, locations or severities; use only values present in tool outputs.
- If a value is missing, write UNKNOWN (do not estimate).
- Severity values in the data are CRITICAL and SAFE; NO_DATA means nothing was recorded in the window.
- Timestamps from get_zone_alerts and get_density_trends are UTC. Days and hours from get_historical_patterns
  are local time in the time zone each pattern row names, so never label them UTC.
- Keep output concise and factual.

Required output format (exact headings):
INCIDENT_FACTS
- zone_id: <value>
- time_window: <value>
- total_alerts: <integer or UNKNOWN>
- severity_observed: <CRITICAL, SAFE, NO_DATA or UNKNOWN, as in totals.severity_observed>
- min_person_count: <integer or UNKNOWN>
- max_person_count: <integer or UNKNOWN>
- latest_alert_utc: <YYYY-MM-DD HH:MM UTC or UNKNOWN>

TIMELINE_EVIDENCE
- <YYYY-MM-DD HH:MM UTC>: <factual event from tool output>
- <YYYY-MM-DD HH:MM UTC>: <factual event from tool output>

TREND_EVIDENCE
- <single paragraph: density trend and anomalies from tool output only>

DATA_QUALITY
- missing_fields: <list or NONE>
- assumptions: NONE
"""


class InvestigatorAgent(GaiaBaseAgent):
    """Agent that retrieves a zone's incident evidence from TimescaleDB and summarizes it."""

    def __init__(self, *, vllm_url: str, model: str, api_key: str) -> None:
        super().__init__(
            vllm_url=vllm_url,
            model=model,
            api_key=api_key,
            system_prompt=_INVESTIGATOR_PROMPT,
            agent_name="InvestigatorAgent",
            max_steps=8,
        )

    def _register_tools(self) -> None:
        @tool
        def get_zone_alerts(zone_id: str, hours: int = 24) -> str:
            """Return alert rows and whole-window totals for a zone.

            hours: lookback in hours; the report's own window replaces it, so it can be omitted.
            When the window has no alerts, the rows are crowd-count observations instead.
            """
            return self._execute_tool_sync(
                "get_zone_alerts",
                {"zone_id": zone_id, "hours": hours},
            )

        @tool
        def get_density_trends(zone_id: str, hours: int = 24) -> str:
            """Return hourly crowd-count and density aggregates for a zone, with UTC hour buckets.

            hours: lookback in hours; the report's own window replaces it, so it can be omitted.
            """
            return self._execute_tool_sync(
                "get_density_trends",
                {"zone_id": zone_id, "hours": hours},
            )

        @tool
        def get_historical_patterns(zone_id: str) -> str:
            """Return recurring weekly crowd patterns for a zone, in the local time zone each row names."""
            return self._execute_tool_sync(
                "get_historical_patterns",
                {"zone_id": zone_id},
            )
