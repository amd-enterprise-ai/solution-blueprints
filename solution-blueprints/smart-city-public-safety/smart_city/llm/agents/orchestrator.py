# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Coordinator for multi-agent incident investigation."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Optional

from smart_city.llm.agents.base import GaiaBaseAgent, TraceStep
from smart_city.llm.agents.investigator import InvestigatorAgent
from smart_city.llm.agents.sop_advisor import SOPAdvisorAgent
from smart_city.llm.agents.tools import execute_tool, parse_hours, source_label
from smart_city.llm.vector_store import MilvusException

logger = logging.getLogger(__name__)

TraceCallback = Callable[[list[TraceStep]], None]

# Reports run one at a time: GAIA agents share process-wide state (the tool registry and the
# endpoint environment variables), and every run drives the same LLM endpoint.
_REPORT_LOCK = asyncio.Lock()

_SECTION_HEADINGS = (
    "INCIDENT_FACTS",
    "TIMELINE_EVIDENCE",
    "TREND_EVIDENCE",
    "DATA_QUALITY",
    "RECOMMENDED_ACTIONS",
    "COMPLIANCE_NOTES",
)

_FACT_FIELDS = (
    "total_alerts",
    "severity_observed",
    "min_person_count",
    "max_person_count",
    "latest_alert_utc",
)

_LIST_ITEM_RE = re.compile(r"^(?:\d+[.)]|[-*\u2022])\s+(?P<item>.+)$")
_TRAILING_CITATION_RE = re.compile(r"\s*\[[^\]]*\]\s*$")
_COMPLIANCE_KEY_RE = re.compile(
    r"^(?:reporting_requirements|escalation_thresholds|privacy_obligations|unresolved_compliance_items)\s*:\s*",
    re.IGNORECASE,
)
_PLACEHOLDER_VALUES = frozenset({"NONE", "N/A", "NA", "UNKNOWN"})

_SOP_FALLBACK_QUERY = (
    "crowd density alert escalation response severity threshold "
    "incident after action report public safety standard operating "
    "procedure data governance privacy notification dispatch"
)

_ACTION_KEYWORDS = (
    "must",
    "should",
    "dispatch",
    "escalat",
    "notify",
    "evac",
    "cordon",
    "monitor",
    "notification",
    "shall",
    "requir",
    "activate",
)

# Checked in this order; each entry is (category, keywords, sentences kept).
_COMPLIANCE_CATEGORIES = (
    ("reporting", ("notify", "notif", "report", "log", "audit", "disclos", "document", "publish"), 2),
    (
        "escalation",
        (
            "escalat",
            "threshold",
            "exceed",
            "critical",
            "supervisor",
            "field unit",
            "emergency operations",
            "activation",
        ),
        2,
    ),
    (
        "privacy",
        (
            "privacy",
            "civil liberties",
            "civil rights",
            "data subject",
            "consent",
            "purpose limitation",
            "bias",
            "disparity",
        ),
        1,
    ),
    ("retention", ("retain", "retention", "purge", "delete", "store"), 1),
)


class OrchestratorAgent:
    """Runs the investigator and the SOP advisor, then assembles the report from their output."""

    def __init__(self, *, vllm_url: str, model: str, api_key: str) -> None:
        self._agent_args: dict[str, Any] = {"vllm_url": vllm_url, "model": model, "api_key": api_key}

    async def run(
        self,
        *,
        zone_id: str,
        hours: int,
        db_pool: Optional[Any],
        vector_store: Optional[Any],
        embedder: Optional[Any],
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        on_trace_update: Optional[TraceCallback] = None,
        location_name: Optional[str] = None,
    ) -> tuple[str, list[TraceStep]]:
        """Investigate the zone, retrieve policy guidance and return the report with its trace.

        Raises:
            ValueError: The date range is not a pair of ISO dates in order.
            RuntimeError: A data source is unavailable or an agent failed, so no report is produced.
        """
        hours = parse_hours(hours)
        from_date, to_date = self._validated_range(from_date, to_date)
        trace: list[TraceStep] = []
        if _REPORT_LOCK.locked():
            self._record(trace, on_trace_update, "OrchestratorAgent", None, "Waiting for the running report to finish.")
        async with _REPORT_LOCK:
            return await self._run_locked(
                zone_id=zone_id,
                hours=hours,
                db_pool=db_pool,
                vector_store=vector_store,
                embedder=embedder,
                from_date=from_date,
                to_date=to_date,
                on_trace_update=on_trace_update,
                location_name=location_name,
                trace=trace,
            )

    async def _run_locked(
        self,
        *,
        zone_id: str,
        hours: int,
        db_pool: Optional[Any],
        vector_store: Optional[Any],
        embedder: Optional[Any],
        from_date: Optional[str],
        to_date: Optional[str],
        on_trace_update: Optional[TraceCallback],
        location_name: Optional[str],
        trace: list[TraceStep],
    ) -> tuple[str, list[TraceStep]]:
        """Run one report; the caller holds ``_REPORT_LOCK``."""
        investigator = InvestigatorAgent(**self._agent_args)
        sop_advisor = SOPAdvisorAgent(**self._agent_args)
        quality_notes: list[str] = []

        if from_date and to_date:
            request = (
                f"Investigate zone '{zone_id}' for {from_date} to {to_date} (UTC dates). "
                "The tools apply this date range automatically."
            )
        else:
            request = f"Investigate zone '{zone_id}' over {self._lookback_label(hours)}."
        self._record(trace, on_trace_update, "OrchestratorAgent", None, f"Delegating to InvestigatorAgent: {request}")

        answer, investigator_trace = await self._run_specialist(
            investigator,
            request,
            trace,
            on_trace_update,
            db_pool=db_pool,
            hours=hours,
            from_date=from_date,
            to_date=to_date,
        )
        incident_summary = self._normalize_investigator_output(self._sanitize_agent_summary(answer))

        unusable = self._unusable_reason(incident_summary, investigator_trace, zone_id)
        if unusable:
            logger.warning("Report for zone %r: the investigator's answer %s; using tool results.", zone_id, unusable)
            rebuilt = self._build_summary_from_trace(
                investigator_trace, zone_id, origin="the investigator's tool results"
            )
            if rebuilt:
                incident_summary = rebuilt
                self._record(
                    trace,
                    on_trace_update,
                    "OrchestratorAgent",
                    None,
                    f"The investigator's answer {unusable}; facts were rebuilt from its tool results.",
                )
            else:
                self._record(
                    trace,
                    on_trace_update,
                    "OrchestratorAgent",
                    None,
                    f"The investigator's answer {unusable}; facts are read directly from the database.",
                )
                incident_summary = await self._run_investigator_tools_direct(
                    zone_id=zone_id,
                    hours=hours,
                    db_pool=db_pool,
                    from_date=from_date,
                    to_date=to_date,
                    trace=trace,
                    on_trace_update=on_trace_update,
                )
            quality_notes.append(
                f"Incident facts were read from database query results because the investigator's answer {unusable}."
            )

        sop_hits = await asyncio.to_thread(
            self._retrieve_sop_hits,
            zone_id=zone_id,
            incident_summary=incident_summary,
            vector_store=vector_store,
            embedder=embedder,
        )
        self._record(
            trace,
            on_trace_update,
            "OrchestratorAgent",
            "search_sop_documents",
            f"Retrieved {len(sop_hits)} policy chunks: {', '.join(hit['source'] for hit in sop_hits[:4])}",
            raw_result=json.dumps({"rows": sop_hits}),
        )

        sop_request = (
            "Recommend actions for the incident below, citing the retrieved policy context.\n\n"
            f"Incident summary:\n{self._compact_agent_context(incident_summary, max_chars=2600)}\n\n"
            "Retrieved policy context:\n"
            f"{self._compact_agent_context(self._format_sop_hits(sop_hits), 1800)}\n\n"
            "Search for more guidance on crowd-density response, escalation, privacy or AI governance "
            "if this context is not enough."
        )
        self._record(
            trace,
            on_trace_update,
            "OrchestratorAgent",
            None,
            f"Delegating to SOPAdvisorAgent with {len(sop_hits)} policy chunks for zone '{zone_id}'.",
        )
        sop_answer, _ = await self._run_specialist(
            sop_advisor,
            sop_request,
            trace,
            on_trace_update,
            vector_store=vector_store,
            embedder=embedder,
        )
        sop_summary = self._sanitize_agent_summary(sop_answer)
        if not sop_summary:
            self._record(
                trace,
                on_trace_update,
                "SOPAdvisorAgent",
                None,
                "Returned no answer; recommended actions are extracted from the retrieved policy text.",
            )

        self._record(
            trace, on_trace_update, "OrchestratorAgent", None, "Synthesizing final report from specialist outputs."
        )
        alerts = self._first_payload(trace, "get_zone_alerts", zone_id, require="totals")
        if alerts is None:
            raise RuntimeError(f"No incident data could be read for zone '{zone_id}'.")
        report = self._synthesize_report(
            zone_id=zone_id,
            hours=hours,
            investigator_summary=incident_summary,
            sop_summary=sop_summary,
            from_date=from_date,
            to_date=to_date,
            sop_hits=sop_hits,
            alerts=alerts,
            trends_payload=self._first_payload(trace, "get_density_trends", zone_id, require="rows"),
            location_name=location_name,
            quality_notes=quality_notes,
        )
        return report, trace

    @staticmethod
    def _lookback_label(hours: int) -> str:
        """Name a lookback in words: "the last hour", "the last 24 hours"."""
        return "the last hour" if hours == 1 else f"the last {hours} hours"

    @staticmethod
    def _validated_range(from_date: Optional[str], to_date: Optional[str]) -> tuple[Optional[str], Optional[str]]:
        """Return the date range as ISO dates, or (None, None) when the report uses a lookback."""
        if not (from_date and to_date):
            return None, None
        start, end = date.fromisoformat(from_date), date.fromisoformat(to_date)
        if start > end:
            raise ValueError(f"from_date {from_date} is after to_date {to_date}.")
        return start.isoformat(), end.isoformat()

    @staticmethod
    def _record(
        trace: list[TraceStep],
        on_trace_update: Optional[TraceCallback],
        agent: str,
        tool: Optional[str],
        summary: str,
        raw_result: Optional[str] = None,
    ) -> None:
        """Append a step to the trace and publish the trace so far."""
        trace.append(
            TraceStep(
                agent=agent,
                tool=tool,
                summary=summary,
                timestamp=datetime.now(timezone.utc),
                raw_result=raw_result,
            )
        )
        if on_trace_update:
            on_trace_update(list(trace))

    @staticmethod
    async def _run_specialist(
        agent: GaiaBaseAgent,
        request: str,
        trace: list[TraceStep],
        on_trace_update: Optional[TraceCallback],
        **run_kwargs: Any,
    ) -> tuple[str, list[TraceStep]]:
        """Run a specialist with its tool steps streamed into the trace, then swap in its post-run trace."""
        slice_start = len(trace)

        def _live_step(step: TraceStep) -> None:
            trace.append(step)
            if on_trace_update:
                on_trace_update(list(trace))

        answer, agent_trace = await agent.run(
            request,
            step_callback=_live_step if on_trace_update else None,
            **run_kwargs,
        )
        if agent_trace:
            del trace[slice_start:]
            trace.extend(agent_trace)
        if on_trace_update:
            on_trace_update(list(trace))
        return answer, agent_trace

    @classmethod
    def _unusable_reason(cls, summary: str, investigator_trace: list[TraceStep], zone_id: str) -> Optional[str]:
        """Say why the investigator's answer cannot carry the report, or None when it can.

        The answer is only kept when the trace also holds this zone's alert totals, which
        replace the figures the model narrated.
        """
        if "INCIDENT_FACTS" not in summary:
            return "could not be parsed"
        if not cls._totals_from_trace(investigator_trace, zone_id):
            return "had no alert totals for this zone"
        return None

    async def _run_investigator_tools_direct(
        self,
        *,
        zone_id: str,
        hours: int,
        db_pool: Optional[Any],
        from_date: Optional[str],
        to_date: Optional[str],
        trace: list[TraceStep],
        on_trace_update: Optional[TraceCallback],
    ) -> str:
        """Query the alert and trend tools directly and build INCIDENT_FACTS from their results.

        Raises:
            RuntimeError: The database is unavailable or returned nothing usable for the zone.
        """
        if db_pool is None:
            raise RuntimeError("The database is unavailable, so the report has no incident data.")
        args: dict[str, Any] = {"zone_id": zone_id, "hours": hours}
        if from_date and to_date:
            args.update(from_ts=from_date, to_ts=to_date)

        steps: list[TraceStep] = []
        for tool_name in ("get_zone_alerts", "get_density_trends"):
            raw_result = await execute_tool(
                tool_name=tool_name,
                args=args,
                db_pool=db_pool,
                vector_store=None,
                embedder=None,
            )
            step = TraceStep(
                agent="OrchestratorAgent",
                tool=tool_name,
                summary=self._summarize_tool_json(raw_result),
                timestamp=datetime.now(timezone.utc),
                raw_result=raw_result,
            )
            steps.append(step)
            trace.append(step)
            if on_trace_update:
                on_trace_update(list(trace))

        summary = self._build_summary_from_trace(
            steps, zone_id, origin="tool results the orchestrator queried directly"
        )
        if not summary:
            raise RuntimeError(f"No incident data could be read for zone '{zone_id}'.")
        return summary

    @staticmethod
    def _payload_zone(payload: dict[str, Any]) -> Optional[str]:
        """Return the zone a tool result describes, if it names one."""
        totals = payload.get("totals")
        if isinstance(totals, dict) and totals.get("zone_id"):
            return str(totals["zone_id"])
        return str(payload["zone_id"]) if payload.get("zone_id") else None

    @classmethod
    def _first_payload(
        cls,
        steps: list[TraceStep],
        tool_name: str,
        zone_id: str,
        *,
        require: str,
    ) -> Optional[dict[str, Any]]:
        """Return the first ``tool_name`` result for this zone that carries a non-empty ``require`` field.

        The zone is checked because the model chooses the tool arguments and can query a
        different zone, and these results override what it narrated.
        """
        for step in steps:
            if step.tool != tool_name or not step.raw_result:
                continue
            try:
                payload = json.loads(step.raw_result)
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict) or not payload.get(require):
                continue
            payload_zone = cls._payload_zone(payload)
            if payload_zone != zone_id:
                logger.debug("Ignoring %s result for zone %r while reporting on %r.", tool_name, payload_zone, zone_id)
                continue
            return payload
        return None

    @classmethod
    def _totals_from_trace(cls, trace: list[TraceStep], zone_id: str) -> dict[str, Any]:
        """Return the alert tool's window aggregates for this zone, or {} when the trace has none."""
        payload = cls._first_payload(trace, "get_zone_alerts", zone_id, require="totals")
        return dict(payload["totals"]) if payload else {}

    @staticmethod
    def _format_event_time(ts_raw: Any, *, include_date: bool) -> str:
        """Format a timestamp, keeping the date when the window covers several."""
        fmt = "%Y-%m-%d %H:%M UTC" if include_date else "%H:%M UTC"
        if isinstance(ts_raw, datetime):
            return ts_raw.strftime(fmt)
        try:
            dt = datetime.fromisoformat(str(ts_raw).replace("+00:00", "").replace("Z", ""))
        except ValueError:
            return str(ts_raw)
        return dt.strftime(fmt)

    @staticmethod
    def _window_label_from_totals(totals: dict[str, Any]) -> str:
        """Describe the aggregated window instead of assuming a fixed lookback."""
        start, end = totals.get("window_start"), totals.get("window_end")
        if not (start and end):
            return "window not reported by tool"
        try:
            start_dt = datetime.fromisoformat(str(start))
            end_dt = datetime.fromisoformat(str(end))
        except ValueError:
            return f"{start} to {end}"
        if start_dt.date() == end_dt.date():
            return f"{start_dt:%Y-%m-%d %H:%M} to {end_dt:%H:%M} UTC"
        return f"{start_dt:%Y-%m-%d %H:%M} to {end_dt:%Y-%m-%d %H:%M} UTC"

    @staticmethod
    def _window_spans_days(
        totals: dict[str, Any],
        from_date: Optional[str],
        to_date: Optional[str],
        hours: int,
    ) -> bool:
        """True when the report window covers more than one calendar day."""
        if from_date and to_date and from_date != to_date:
            return True
        start, end = totals.get("window_start"), totals.get("window_end")
        if start and end:
            try:
                return datetime.fromisoformat(str(end)) - datetime.fromisoformat(str(start)) > timedelta(days=1)
            except ValueError:
                pass
        return hours > 24

    @classmethod
    def _apply_measured_totals(
        cls,
        facts: dict[str, str],
        totals: dict[str, Any],
        *,
        window_label: str,
        include_date: bool,
    ) -> dict[str, str]:
        """Replace narrated figures with the ones aggregated over the window.

        The investigator states these in prose, which drifts from the database. The tool
        result carries them as data, so that wins wherever it is available.
        """
        measured = dict(facts)
        for key in (
            "total_alerts",
            "total_observations",
            "min_person_count",
            "max_person_count",
            "severity_observed",
        ):
            if totals.get(key) is not None:
                measured[key] = str(totals[key])
        measured["time_window"] = window_label
        if totals.get("latest_timestamp"):
            measured["latest_alert_utc"] = cls._format_event_time(
                totals["latest_timestamp"],
                include_date=include_date,
            )
        return measured

    @classmethod
    def _synthesize_report(
        cls,
        *,
        zone_id: str,
        hours: int,
        investigator_summary: str,
        sop_summary: str,
        from_date: Optional[str],
        to_date: Optional[str],
        sop_hits: list[dict[str, str]],
        alerts: dict[str, Any],
        trends_payload: Optional[dict[str, Any]],
        location_name: Optional[str],
        quality_notes: list[str],
    ) -> str:
        """Assemble the report markdown.

        The figures, the timeline and the trend come from ``alerts`` and ``trends_payload``,
        the results of the alert and trend tools, and not from what the investigator
        wrote about them. The recommendations come from the SOP advisor.
        """
        if from_date and to_date:
            window_label = f"{from_date} to {to_date} (UTC)"
        else:
            window_label = cls._lookback_label(hours)
        alert_totals = alerts["totals"]
        include_date = cls._window_spans_days(alert_totals, from_date, to_date, hours)
        facts = cls._apply_measured_totals(
            cls._parse_incident_facts(investigator_summary),
            alert_totals,
            window_label=window_label,
            include_date=include_date,
        )
        severity = str(facts.get("severity_observed") or "UNKNOWN").upper()
        blurb = cls._build_facts_blurb(facts)

        notes = list(quality_notes)
        missing = cls._missing_fields(facts)
        if missing and severity != "NO_DATA":
            notes.append(f"Fields missing from the incident data: {', '.join(missing)}.")

        actions, compliance_notes, advisor_found_none = cls._parse_sop_recommendations(sop_summary)
        if not actions:
            actions = cls._build_actions_from_hits(sop_hits)
            if actions:
                if advisor_found_none:
                    reason = "found no applicable guidance"
                elif sop_summary:
                    reason = "returned no recommendations in the expected format"
                else:
                    reason = "returned no answer"
                notes.append(
                    f"The SOP advisor {reason}, so the recommended actions are sentences "
                    "extracted from the retrieved policy text."
                )
        if not compliance_notes:
            compliance_notes = cls._build_compliance_notes_from_hits(sop_hits)

        timeline = "\n".join(cls._timeline_from_rows(alerts, include_date))
        trend = cls._trend_summary(trends_payload, include_date) or "No hourly trend data was available."

        lines = [
            "## INCIDENT REPORT",
            "",
            "**Classification:** OFFICIAL – RESTRICTED",
            "**Prepared by:** Smart City AI Safety System",
            "**Report Version:** 1.0",
            "",
            "## 1. Executive Summary",
            cls._build_executive_summary(
                zone_id=zone_id,
                location_name=location_name,
                window_label=window_label,
                severity=severity,
                facts_blurb=blurb,
                actions=actions,
            ),
            "",
            "## 2. Incident Timeline",
            timeline,
            "",
            "## 3. Trend Analysis",
            trend,
            "",
            "## 4. Risk Assessment",
            "",
            "| Risk Factor | Level | Rationale |",
            "|---|---|---|",
            *cls._build_risk_rows(severity=severity, facts=facts),
            "",
            "## 5. Recommended Actions",
            cls._build_actions(actions) if actions else "No policy guidance matching this incident was retrieved.",
            "",
            "## 6. Compliance Notes",
            compliance_notes or "The retrieved policy text contains no compliance notes for this incident.",
            "",
        ]
        if notes:
            lines.extend(["## 7. Data Quality", *[f"- {note}" for note in notes], ""])
        lines.append("*End of Report*")
        return "\n".join(lines).strip()

    @staticmethod
    def _clean_text(value: str) -> str:
        """Collapse repeated whitespace for report-friendly prose."""
        return " ".join((value or "").split()).strip()

    @classmethod
    def _compact_agent_context(cls, value: str, max_chars: int) -> str:
        """Trim long evidence blocks before handing them back to the LLM."""
        clean = (value or "").strip()
        if len(clean) <= max_chars:
            return clean
        head_chars = max(1, int(max_chars * 0.72))
        tail_chars = max(1, max_chars - head_chars - 120)
        return (
            clean[:head_chars].rstrip()
            + "\n\n[... middle evidence compacted to fit LLM context ...]\n\n"
            + clean[-tail_chars:].lstrip()
        )

    @classmethod
    def _summarize_tool_json(cls, raw_result: str) -> str:
        """Return a compact trace summary for JSON tool output."""
        try:
            payload = json.loads(raw_result)
        except (json.JSONDecodeError, TypeError, ValueError):
            return cls._clean_text(raw_result)[:220]
        rows = payload.get("rows", []) if isinstance(payload, dict) else []
        if isinstance(rows, list):
            note = payload.get("note") if isinstance(payload, dict) else None
            suffix = f"; {note}" if note else ""
            return f"Retrieved {len(rows)} row(s){suffix}."
        return cls._clean_text(raw_result)[:220]

    @classmethod
    def _sanitize_agent_summary(cls, text: str) -> str:
        """Strip GAIA wrapper text and keep the final answer body."""
        raw = (text or "").replace("\r\n", "\n").strip()
        if not raw:
            return ""

        # Prefer explicit `"answer": "..."` payloads when present.
        answer_match = re.search(r'"answer"\s*:\s*"((?:\\.|[^"\\])*)"', raw, re.DOTALL)
        if answer_match:
            try:
                # json.loads unescapes the string value safely.
                decoded = json.loads(f'"{answer_match.group(1)}"')
                if decoded.strip():
                    raw = decoded.strip()
            except (json.JSONDecodeError, ValueError):
                pass

        message_match = re.search(
            r'"answer"\s*:\s*\{[^{}]*"message"\s*:\s*"((?:\\.|[^"\\])*)"',
            raw,
            re.DOTALL,
        )
        if message_match:
            try:
                decoded = json.loads(f'"{message_match.group(1)}"')
                if decoded.strip():
                    raw = decoded.strip()
            except (json.JSONDecodeError, ValueError):
                pass

        # GAIA's own status text, which is never part of an agent's answer.
        noise_patterns = [
            r"⚠️\s*Reached maximum steps limit.*$",
            r"Completed \d+ steps using these tools:.*$",
            r"To continue or complete this task:.*$",
            r'^\{"thought":.*"goal":.*\}\s*$',
        ]
        for pattern in noise_patterns:
            raw = re.sub(pattern, "", raw, flags=re.IGNORECASE | re.DOTALL).strip()

        if raw.startswith("{") and raw.endswith("}"):
            try:
                payload = json.loads(raw)
                if isinstance(payload, dict):
                    answer = payload.get("answer")
                    if isinstance(answer, str):
                        return answer.strip()
                    if isinstance(answer, dict):
                        message = answer.get("message")
                        if isinstance(message, str) and message.strip():
                            return message.strip()
            except (json.JSONDecodeError, TypeError, ValueError):
                # Brace-wrapped text that is not JSON: drop the braces.
                raw = raw[1:-1].strip()

        if raw.startswith('"') and not raw.startswith('"{'):
            raw = raw.lstrip('"').rstrip('"').strip()

        return raw.strip()

    @classmethod
    def _split_sentences(cls, value: str) -> list[str]:
        """Split a block of prose into simple sentence-like chunks."""
        cleaned = cls._clean_text(value)
        if not cleaned:
            return []
        parts = re.split(r"(?<=[.!?])\s+", cleaned)
        return [part.strip() for part in parts if part.strip()]

    @classmethod
    def _build_executive_summary(
        cls,
        *,
        zone_id: str,
        location_name: Optional[str],
        window_label: str,
        severity: str,
        facts_blurb: str,
        actions: list[str],
    ) -> str:
        """Create a compact executive summary from the measured facts and the first action."""
        where = f"{location_name} (zone {zone_id})" if location_name and location_name != zone_id else f"zone {zone_id}"
        if severity == "NO_DATA":
            parts = [
                f"This report covers {where} for {window_label}. No crowd data was recorded for this zone "
                "in that window, so no severity could be assessed."
            ]
        else:
            parts = [f"This report covers {where} for {window_label} and records an assessed severity of {severity}."]
            parts.extend(cls._split_sentences(facts_blurb)[:2])
        if actions:
            first_action = _TRAILING_CITATION_RE.sub("", actions[0]).strip().rstrip(".")
            if first_action:
                parts.append(f"Recommended first action: {first_action}.")
        return " ".join(parts)

    @classmethod
    def _normalize_investigator_output(cls, text: str) -> str:
        """Convert JSON-format investigator output to markdown section text.

        Handles:
        - Full JSON: {"INCIDENT_FACTS": {...}, ...}
        - Partial JSON (missing outer braces): "INCIDENT_FACTS": {...}, ...
        - Markdown section format (passthrough)
        - Mixed/truncated formats: regex field extraction
        """
        stripped = text.strip()

        # Strip stray leading/trailing quote chars from LLM output.
        if stripped.startswith('"') and not stripped.startswith('"{'):
            stripped = stripped.lstrip('"').rstrip('"').strip()

        if re.search(r"(?:^|\n)\*{0,2}INCIDENT_FACTS\*{0,2}:?[ \t]*\n", stripped):
            return stripped

        payload: dict[str, Any] = {}
        for attempt in (stripped, f"{{{stripped}}}"):
            try:
                obj = json.loads(attempt)
                if isinstance(obj, dict):
                    payload = obj
                    break
            except (json.JSONDecodeError, TypeError, ValueError):
                pass

        if not payload and '"INCIDENT_FACTS"' in stripped:
            return cls._regex_extract_incident_text(stripped)

        if not payload:
            return stripped

        lines: list[str] = []
        facts = payload.get("INCIDENT_FACTS", {})
        if isinstance(facts, dict) and facts:
            lines.append("INCIDENT_FACTS")
            for k, v in facts.items():
                lines.append(f"- {k}: {v}")
            lines.append("")

        timeline = payload.get("TIMELINE_EVIDENCE", [])
        if timeline:
            lines.append("TIMELINE_EVIDENCE")
            items = timeline if isinstance(timeline, list) else [timeline]
            for item in items:
                if isinstance(item, dict):
                    # {"HH:MM UTC": "event desc"} format
                    for ts, desc in item.items():
                        lines.append(f"- {ts}: {desc}")
                else:
                    entry = str(item).strip()
                    lines.append(entry if entry.startswith("- ") else f"- {entry}")
            lines.append("")

        trend = payload.get("TREND_EVIDENCE", "")
        if trend:
            lines.append("TREND_EVIDENCE")
            items = trend if isinstance(trend, list) else [trend]
            for item in items:
                entry = str(item).strip()
                lines.append(entry if entry.startswith("- ") else f"- {entry}")
            lines.append("")

        data_quality = payload.get("DATA_QUALITY", {})
        if data_quality:
            lines.append("DATA_QUALITY")
            if isinstance(data_quality, dict):
                for k, v in data_quality.items():
                    lines.append(f"- {k}: {v}")
            else:
                lines.append(f"- {data_quality}")
            lines.append("")

        return "\n".join(lines).strip() if lines else stripped

    @classmethod
    def _regex_extract_incident_text(cls, text: str) -> str:
        """Extract incident fields from unstructured/partial JSON via regex."""
        fields = ("zone_id", "time_window", *_FACT_FIELDS)
        facts: dict[str, str] = {}
        for field in fields:
            m = re.search(
                rf'"{re.escape(field)}"\s*:\s*"?([^",\n\}}]+)',
                text,
            )
            if m:
                facts[field] = m.group(1).strip().rstrip('"')

        lines = ["INCIDENT_FACTS"]
        for k, v in facts.items():
            lines.append(f"- {k}: {v}")
        lines.append("")

        ts_matches = re.findall(
            r'"(\d{1,2}:\d{2}\s*UTC)"\s*:\s*"([^"]+)"',
            text,
        )
        if ts_matches:
            lines.append("TIMELINE_EVIDENCE")
            for ts, desc in ts_matches[:8]:
                lines.append(f"- {ts}: {desc}")
            lines.append("")

        missing = [field for field in fields if field not in facts]
        lines.append("DATA_QUALITY")
        lines.append(f"- missing_fields: {', '.join(missing) if missing else 'NONE'}")
        lines.append("- assumptions: NONE")
        return "\n".join(lines)

    @classmethod
    def _extract_named_section(cls, text: str, heading: str) -> str:
        """Return the lines under a heading, up to the next known heading, with line breaks kept.

        Accepts bold markers, an optional colon and trailing spaces around a heading.
        """
        heading_pat = rf"\*{{0,2}}{heading}\*{{0,2}}:?[ \t]*"
        next_heading = rf"\*{{0,2}}(?:{'|'.join(_SECTION_HEADINGS)})\*{{0,2}}:?[ \t]*"
        pattern = rf"(?:^|\n){heading_pat}\n(?P<body>.*?)(?=\n{next_heading}(?:\n|$)|\Z)"
        match = re.search(pattern, text or "", flags=re.DOTALL)
        if not match:
            return ""
        return "\n".join(line.strip() for line in match.group("body").splitlines() if line.strip())

    @classmethod
    def _parse_incident_facts(cls, text: str) -> dict[str, str]:
        """Parse the INCIDENT_FACTS key/value bullets."""
        facts: dict[str, str] = {}
        for line in cls._extract_named_section(text, "INCIDENT_FACTS").splitlines():
            item = re.sub(r"\*{1,2}", "", line).strip().lstrip("-*\u2022 ").strip()
            if ":" not in item:
                continue
            key, value = item.split(":", 1)
            key = key.strip().lower()
            if key:
                facts[key] = value.strip()
        return facts

    @staticmethod
    def _as_int(value: Any) -> Optional[int]:
        """Read an integer from a fact value such as "12" or "12 persons"."""
        match = re.search(r"-?\d+", str(value)) if value is not None else None
        return int(match.group()) if match else None

    @staticmethod
    def _persons(count: Any) -> str:
        """Return "1 person" or "N persons"."""
        return f"{count} person" if str(count) == "1" else f"{count} persons"

    @classmethod
    def _missing_fields(cls, facts: dict[str, str]) -> list[str]:
        """Return the incident fact fields that have no value."""
        return [field for field in _FACT_FIELDS if str(facts.get(field) or "UNKNOWN").strip().upper() == "UNKNOWN"]

    @classmethod
    def _build_facts_blurb(cls, facts: dict[str, str]) -> str:
        """Describe the measured facts in a few sentences."""
        if not facts:
            return "No structured incident data was available."
        severity = str(facts.get("severity_observed") or "UNKNOWN").upper()
        if severity == "NO_DATA":
            return (
                "No crowd data was recorded for this zone in the requested window. The window may fall "
                "outside the data retention period, or no sensor reported for this zone."
            )

        alerts = cls._as_int(facts.get("total_alerts"))
        low = cls._as_int(facts.get("min_person_count"))
        high = cls._as_int(facts.get("max_person_count"))
        observations = cls._as_int(facts.get("total_observations"))
        raw_latest = str(facts.get("latest_alert_utc") or "").strip()
        latest = None
        if raw_latest and raw_latest.upper() != "UNKNOWN":
            latest = raw_latest.replace(" UTC", "").strip() + " UTC" if "UTC" in raw_latest else raw_latest

        if low is None or high is None:
            counts = None
        elif low == high:
            counts = f"of {cls._persons(low)}"
        else:
            counts = f"between {low} and {cls._persons(high)}"

        sentences: list[str] = []
        if alerts:
            noun = "alert was" if alerts == 1 else "alerts were"
            sentence = f"{alerts} {severity} {noun} recorded in the reporting window"
            sentences.append(f"{sentence}, with crowd counts {counts}." if counts else f"{sentence}.")
            if latest:
                sentences.append(f"The most recent alert was at {latest}.")
            return " ".join(sentences)

        if alerts == 0:
            sentences.append("No alerts were raised in the reporting window.")
        else:
            sentences.append("The number of alerts in the reporting window is unknown.")
        prefix = f"Across {observations} observations, crowd" if observations else "Crowd"
        if counts and severity == "SAFE":
            sentences.append(f"{prefix} counts were {counts} and stayed within SAFE limits.")
        elif counts and severity == "CRITICAL":
            sentences.append(f"{prefix} counts were {counts} and reached CRITICAL at peak.")
        elif counts:
            sentences.append(f"{prefix} counts were {counts}.")
        else:
            sentences.append("Crowd counts were not available.")
        if latest:
            sentences.append(f"The most recent observation was at {latest}.")
        return " ".join(sentences)

    @classmethod
    def _density_rationale(cls, facts: dict[str, str], severity: str) -> str:
        """Summarize the alert count and crowd range for the risk table."""
        if severity == "NO_DATA":
            return "No crowd data was recorded in the window."
        alerts = cls._as_int(facts.get("total_alerts"))
        low = cls._as_int(facts.get("min_person_count"))
        high = cls._as_int(facts.get("max_person_count"))
        if alerts is None:
            alert_part = "Alert count unknown"
        elif alerts == 0:
            alert_part = "No alerts"
        else:
            alert_part = f"{alerts} {'alert' if alerts == 1 else 'alerts'}"
        if low is None or high is None:
            count_part = "crowd counts unknown"
        elif low == high:
            count_part = f"crowd count of {cls._persons(low)}"
        else:
            count_part = f"crowd counts between {low} and {cls._persons(high)}"
        return f"{alert_part}; {count_part}."

    @classmethod
    def _build_risk_rows(cls, *, severity: str, facts: dict[str, str]) -> list[str]:
        """Build the risk-assessment table rows from the measured severity."""
        if severity == "CRITICAL":
            escalation = "HIGH"
            escalation_reason = (
                "The zone reached its CRITICAL threshold; see Recommended Actions for the response steps."
            )
        elif severity == "SAFE":
            escalation = "LOW"
            escalation_reason = "The zone stayed below its CRITICAL threshold in the reporting window."
        else:
            escalation = "UNKNOWN"
            escalation_reason = "There is not enough data to assess escalation."
        level = severity.replace("_", " ")
        rows = [
            ("Crowd Density", level, cls._density_rationale(facts, severity)),
            ("Public Safety Risk", level, "See Compliance Notes for the obligations that apply."),
            ("Escalation Potential", escalation, escalation_reason),
        ]
        return [f"| {factor} | {level} | {rationale.replace('|', '/')} |" for factor, level, rationale in rows]

    @staticmethod
    def _split_inline_numbering(text: str) -> list[str]:
        """Split "1. a 2. b 3. c" at its sequential item numbers."""
        starts: list[int] = []
        expected = 1
        cursor = 0
        while True:
            match = re.compile(rf"(?:^|(?<=\s)){expected}[.)]\s+").search(text, cursor)
            if match is None:
                break
            starts.append(match.start())
            cursor = match.end()
            expected += 1
        if len(starts) < 2:
            return [text]
        return [text[begin:end].strip() for begin, end in zip(starts, starts[1:] + [len(text)])]

    @classmethod
    def _split_numbered_items(cls, block: str) -> list[str]:
        """Split a numbered or bulleted list into items; an unmarked line continues the item above.

        A list written on a single line is split only at its sequential numbers (1., 2., 3.),
        so a number inside an item, such as "Section 7.", stays where it is.
        """
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if len(lines) == 1:
            lines = cls._split_inline_numbering(lines[0])
        items: list[str] = []
        for line in lines:
            match = _LIST_ITEM_RE.match(line)
            if match:
                items.append(match.group("item").strip())
            elif items:
                items[-1] = f"{items[-1]} {line}"
            else:
                items.append(line)
        return [item for item in items if item]

    @classmethod
    def _parse_sop_recommendations(cls, sop_summary: str) -> tuple[list[str], str, bool]:
        """Parse the advisor's answer into (actions, compliance notes, found no guidance)."""
        if "NO_SOP_FOUND" in sop_summary:
            return [], "", True

        actions_block = cls._extract_named_section(sop_summary, "RECOMMENDED_ACTIONS")
        actions = [cls._clean_text(item) for item in cls._split_numbered_items(actions_block)] if actions_block else []
        if not actions:
            # Bulleted recommendations elsewhere in the answer count only when they cite a source.
            for line in sop_summary.splitlines():
                item = line.strip()
                if not item.startswith(("-", "*")):
                    continue
                cleaned = cls._clean_text(item.strip("-* "))
                if _COMPLIANCE_KEY_RE.match(cleaned):
                    continue
                if "[" in cleaned and "]" in cleaned:
                    actions.append(cleaned)

        compliance_block = cls._extract_named_section(sop_summary, "COMPLIANCE_NOTES")
        compliance_notes = cls._clean_compliance_block(compliance_block) if compliance_block else ""
        return actions[:5], compliance_notes, False

    @classmethod
    def _clean_compliance_block(cls, block: str) -> str:
        """Turn the advisor's key: value compliance lines into plain bullets.

        Drops the four known keys and the NONE placeholders, so each bullet reads as a sentence.
        """
        lines: list[str] = []
        placeholders = 0
        for raw in block.splitlines():
            # The model writes **key**: value, so bold has to go before the key match.
            stripped = re.sub(r"\*{1,2}", "", raw).strip().lstrip("-*\u2022 ").strip()
            cleaned = _COMPLIANCE_KEY_RE.sub("", stripped).strip()
            if not cleaned:
                continue
            if cleaned.strip(" .\t").upper() in _PLACEHOLDER_VALUES:
                placeholders += 1
                continue
            lines.append(f"- {cleaned}")
        if lines:
            return "\n".join(lines)
        if placeholders:
            return "- No outstanding compliance items were reported."
        return ""

    @staticmethod
    def _is_table_row_sentence(sentence: str) -> bool:
        """Return True if sentence looks like a threshold table row."""
        if re.match(
            r"^(safe|high|medium|low|critical|emergency)\s+crowd",
            sentence,
            re.IGNORECASE,
        ):
            return True
        if "%" in sentence and "threshold" in sentence.lower():
            return True
        return False

    @classmethod
    def _is_candidate_sentence(cls, sentence: str) -> bool:
        """True for a complete sentence that is not a flattened table row."""
        return bool(sentence) and not sentence[0].islower() and not cls._is_table_row_sentence(sentence)

    @classmethod
    def _build_actions_from_hits(cls, hits: list[dict[str, str]]) -> list[str]:
        """Extract one directive sentence per retrieved document, cited to that document."""
        actions: list[str] = []
        seen_sources: set[str] = set()
        for hit in hits:
            source = hit.get("source") or "unknown source"
            if source in seen_sources:
                continue
            sentence = next(
                (
                    s
                    for s in cls._split_sentences(hit.get("text", ""))
                    if cls._is_candidate_sentence(s) and any(keyword in s.lower() for keyword in _ACTION_KEYWORDS)
                ),
                None,
            )
            if sentence:
                actions.append(f"{cls._clean_text(sentence)} [{source}]")
                seen_sources.add(source)
            if len(actions) >= 4:
                break
        return actions

    @classmethod
    def _build_compliance_notes_from_hits(cls, hits: list[dict[str, str]]) -> str:
        """Collect reporting, escalation, privacy and retention sentences from the retrieved text.

        Each category takes at most one sentence per document, and every sentence is quoted with
        the document it came from.
        """
        picked: dict[str, list[str]] = {name: [] for name, _, _ in _COMPLIANCE_CATEGORIES}
        used: dict[str, set[str]] = {name: set() for name, _, _ in _COMPLIANCE_CATEGORIES}
        for hit in hits:
            source = hit.get("source") or "unknown source"
            for sentence in cls._split_sentences(hit.get("text", "")):
                if not cls._is_candidate_sentence(sentence):
                    continue
                lowered = sentence.lower()
                for name, keywords, limit in _COMPLIANCE_CATEGORIES:
                    if len(picked[name]) < limit and source not in used[name] and any(k in lowered for k in keywords):
                        picked[name].append(f"{cls._clean_text(sentence)} [{source}]")
                        used[name].add(source)
                        break

        lines = [f"- {' '.join(items)}" for items in picked.values() if items]
        cited = sorted(set().union(*used.values()))
        if cited:
            lines.append(f"- Sources: {', '.join(cited)}.")
        return "\n".join(lines)

    @classmethod
    def _build_actions(cls, actions: list[str]) -> str:
        """Render a numbered recommendation list."""
        return "\n".join(f"{index}. {cls._clean_text(action)}" for index, action in enumerate(actions, start=1))

    @classmethod
    def _trend_summary(cls, payload: Optional[dict[str, Any]], include_date: bool) -> str:
        """Summarize get_density_trends buckets, or return "" when there are none."""
        if not payload:
            return ""
        buckets: list[tuple[str, float, int]] = []
        for row in payload.get("rows") or []:
            try:
                buckets.append(
                    (str(row.get("hour_bucket", "")), float(row.get("avg_count", 0.0)), int(row.get("peak_count", 0)))
                )
            except (AttributeError, TypeError, ValueError):
                continue
        if not buckets:
            return ""

        def _when(ts: str) -> str:
            return cls._format_event_time(ts, include_date=include_date)

        busiest = max(buckets, key=lambda bucket: bucket[1])
        if len(buckets) == 1:
            text = (
                f"One hourly bucket was recorded, starting {_when(busiest[0])}: average "
                f"{busiest[1]:.1f} persons, peak {busiest[2]}."
            )
        else:
            quietest = min(buckets, key=lambda bucket: bucket[1])
            text = (
                f"Across {len(buckets)} hourly buckets, the average crowd count ranged from "
                f"{quietest[1]:.1f} to {busiest[1]:.1f} persons. The busiest hour started "
                f"{_when(busiest[0])} (average {busiest[1]:.1f}, peak {busiest[2]})."
            )
        if payload.get("truncated_to_recent_hours"):
            text += f" Only the most recent {len(buckets)} hours were analysed."
        return text

    @classmethod
    def _retrieve_sop_hits(
        cls,
        *,
        zone_id: str,
        incident_summary: str,
        vector_store: Optional[Any],
        embedder: Optional[Any],
    ) -> list[dict[str, str]]:
        """Return the best chunk per source document for the incident summary.

        The fixed queries are tried only when the summary search fails or returns nothing.
        Blocking: run it in a worker thread.

        Raises:
            RuntimeError: The policy index is unavailable, every search failed, or nothing matched.
        """
        if vector_store is None or embedder is None:
            raise RuntimeError("The policy index is unavailable, so the report cannot cite policy.")

        queries: list[str] = []
        primary = cls._compact_agent_context(incident_summary.strip(), 1200)
        if primary:
            queries.append(primary)
        queries.append(_SOP_FALLBACK_QUERY)
        queries.append(f"crowd density alert escalation response zone {zone_id}")

        failure: Optional[Exception] = None
        for idx, query in enumerate(queries):
            try:
                hits = cls._search_sop(query, vector_store, embedder)
            except (KeyError, MilvusException, OSError, RuntimeError, TypeError, ValueError) as exc:
                logger.warning("Policy search failed: %s", exc)
                failure = exc
                continue
            if hits:
                if idx > 0:
                    logger.info("Policy search used fallback query #%d for zone '%s'.", idx, zone_id)
                return hits
        if failure is not None:
            raise RuntimeError(f"Policy retrieval failed: {failure}") from failure
        raise RuntimeError("No policy documents matched this incident.")

    @classmethod
    def _search_sop(
        cls,
        query: str,
        vector_store: Any,
        embedder: Any,
    ) -> list[dict[str, str]]:
        """Run one embed and search pass and return up to 6 hits, one per source document."""
        raw_hits = vector_store.search(embedder.embed_one(query), top_k=20)

        best_by_source: dict[str, dict[str, Any]] = {}
        for hit in raw_hits:
            text = cls._clean_text(str(hit.get("text", "")))
            if not text:
                continue
            source = source_label(hit.get("metadata"))
            score = float(hit.get("score") or 0)
            existing = best_by_source.get(source)
            if existing is None or score > float(existing["_score"]):
                best_by_source[source] = {"source": source, "text": text, "_score": score}

        ranked = sorted(best_by_source.values(), key=lambda hit: hit["_score"], reverse=True)[:6]
        return [{"source": hit["source"], "text": hit["text"]} for hit in ranked]

    @classmethod
    def _format_sop_hits(cls, hits: list[dict[str, str]]) -> str:
        """Format retrieved SOP chunks for LLM handoff context."""
        lines: list[str] = []
        for idx, hit in enumerate(hits, start=1):
            snippet = hit["text"][:280]
            lines.append(f"{idx}. [{hit['source']}] {snippet}")
        return "\n".join(lines) if lines else "NONE"

    @classmethod
    def _timeline_from_rows(cls, alerts: dict[str, Any], include_date: bool) -> list[str]:
        """List the most recent rows of an alert tool result as timeline lines, newest first."""
        observations_only = alerts["totals"].get("source") == "crowd_counts"
        timeline: list[str] = []
        for row in (alerts.get("rows") or [])[:8]:
            when = cls._format_event_time(row.get("timestamp", ""), include_date=include_date)
            count = cls._persons(row.get("person_count", "?"))
            severity = row.get("severity") or "UNKNOWN"
            if observations_only:
                timeline.append(f"- {when}: {count} observed, severity {severity}")
            elif row.get("threshold") is not None:
                timeline.append(f"- {when}: {severity} alert with {count}, threshold {row['threshold']}")
            else:
                timeline.append(f"- {when}: {severity} alert with {count}")
        return timeline or ["- No alerts or observations were recorded in the window."]

    @classmethod
    def _build_summary_from_trace(cls, steps: list[TraceStep], zone_id: str, *, origin: str) -> str:
        """Build INCIDENT_FACTS for the zone from tool results, or return "" when none can be used.

        Args:
            origin: Where the results came from, recorded under DATA_QUALITY.
        """
        alerts = cls._first_payload(steps, "get_zone_alerts", zone_id, require="totals")
        if alerts is None:
            return ""
        totals = alerts["totals"]
        include_date = cls._window_spans_days(totals, None, None, 24)

        latest_raw = totals.get("latest_timestamp")
        facts: dict[str, Any] = {
            "zone_id": zone_id,
            "time_window": cls._window_label_from_totals(totals),
            "total_alerts": totals.get("total_alerts", "UNKNOWN"),
            "severity_observed": totals.get("severity_observed", "UNKNOWN"),
            "min_person_count": totals.get("min_person_count", "UNKNOWN"),
            "max_person_count": totals.get("max_person_count", "UNKNOWN"),
            "latest_alert_utc": (
                cls._format_event_time(latest_raw, include_date=include_date) if latest_raw else "UNKNOWN"
            ),
        }
        if "total_observations" in totals:
            facts["total_observations"] = totals["total_observations"]

        timeline = cls._timeline_from_rows(alerts, include_date)

        trends = cls._first_payload(steps, "get_density_trends", zone_id, require="rows")
        trend = cls._trend_summary(trends, include_date) or "No hourly trend data was available."

        missing = [field for field in _FACT_FIELDS if facts.get(field) in (None, "UNKNOWN")]
        lines = ["INCIDENT_FACTS", *[f"- {key}: {value}" for key, value in facts.items()], ""]
        lines.extend(["TIMELINE_EVIDENCE", *timeline, ""])
        lines.extend(["TREND_EVIDENCE", f"- {trend}", ""])
        lines.extend(
            [
                "DATA_QUALITY",
                f"- missing_fields: {', '.join(missing) if missing else 'NONE'}",
                f"- assumptions: built from {origin}",
            ]
        )
        return "\n".join(lines)
