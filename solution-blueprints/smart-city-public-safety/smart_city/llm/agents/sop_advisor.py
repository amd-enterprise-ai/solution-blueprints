# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""SOP recommendation specialist agent."""

from smart_city.llm.agents.base import GaiaBaseAgent, tool

_SOP_ADVISOR_PROMPT = """\
You are SOPAdvisorAgent for a smart city operations center.

Goal:
- Extract actionable operational guidance from the retrieved policy context.
- Convert governance obligations into prioritized recommendations.
- Cite the retrieved context for every recommendation.

Rules:
- Use the tool to search for more evidence if the provided context is not enough.
- Do not invent sources or policy text.
- Keep recommendations operational and concise.
- Every recommendation must include at least one citation in [brackets], using the source names given in
  the context.
- Match the recommendations to the severity in the incident summary: for a SAFE or NO_DATA zone, recommend
  monitoring and record-keeping steps rather than dispatch.
- Prefer standard operating procedures for response steps and thresholds, and policy documents for reporting,
  retention and privacy obligations. Governance, compliance and data policy documents are valid sources; a
  dedicated crowd-management SOP is not required.
- If no retrieved text applies to the incident, output exactly: NO_SOP_FOUND

Required output format (use these exact headings):
RECOMMENDED_ACTIONS
1. <action> [citation]
2. <action> [citation]
3. <action> [citation]

COMPLIANCE_NOTES
- reporting_requirements: <from retrieved policy text or NONE>
- escalation_thresholds: <from retrieved policy text or NONE>
- privacy_obligations: <from retrieved policy text or NONE>
- unresolved_compliance_items: <list or NONE>
"""


class SOPAdvisorAgent(GaiaBaseAgent):
    """Agent that turns retrieved policy text into cited recommendations."""

    def __init__(self, *, vllm_url: str, model: str, api_key: str) -> None:
        super().__init__(
            vllm_url=vllm_url,
            model=model,
            api_key=api_key,
            system_prompt=_SOP_ADVISOR_PROMPT,
            agent_name="SOPAdvisorAgent",
            max_steps=3,
        )

    def _register_tools(self) -> None:
        @tool
        def search_sop_documents(query: str) -> str:
            """Return the policy and SOP chunks most similar to the query, each with its source name."""
            return self._execute_tool_sync(
                "search_sop_documents",
                {"query": query},
            )
