# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

{{/* Standard Release Helpers */}}
{{- define "release.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "release.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- include "release.name" . }}-{{ .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{/*
URL Helper for MCP Server (Internal Cluster DNS).

The agent-app cannot function without the MCP server: its wait-for-dependencies
initContainer polls MCP_URL in an unbounded loop, so a dangling address leaves the
pod stuck in Init forever with no diagnostic. Refuse to render instead. This helper
is only reached from agent-app-deployment.yaml, so disabling both toggles together
still renders the remaining services.
*/}}
{{- define "mcp-server.url" -}}
{{- if not .Values.knowledgeMcp.enabled -}}
{{- fail "agentApp requires the knowledge MCP server. Set knowledgeMcp.enabled=true, or disable agentApp.enabled as well." -}}
{{- end -}}
http://{{ include "release.fullname" . }}-knowledge-mcp:{{ .Values.knowledgeMcp.port }}/mcp
{{- end -}}

{{/*
URL for ChromaDB - delegates to the subchart's own aim-chromadb.url helper so the
service name stays in sync with chromadb.nameOverride / fullnameOverride and with
chromadb.existingService handling. .Chart.Name must match the alias in Chart.yaml.
Use CHROMADB_URL env var so backend.py prefers the full URL over CHROMADB_HOST/PORT.
*/}}
{{- define "chromadb.url" -}}
{{- $sub := dict
      "Values" (merge (dict) .Values.chromadb)
      "Release" .Release
      "Chart" (dict "Name" "chromadb")
-}}
{{- include "aim-chromadb.url" $sub -}}
{{- end -}}

{{/*
Base URL for the Embedding service - delegates to the subchart's own aim-embedding.url
helper for the same reason as chromadb.url above. .Chart.Name must match the alias in
Chart.yaml. Append /v1/embeddings in the Deployment template for the vLLM
OpenAI-compatible API path.
*/}}
{{- define "embedding.baseUrl" -}}
{{- $sub := dict
      "Values" (merge (dict) .Values.embedding)
      "Release" .Release
      "Chart" (dict "Name" "embedding")
-}}
{{- include "aim-embedding.url" $sub -}}
{{- end -}}
