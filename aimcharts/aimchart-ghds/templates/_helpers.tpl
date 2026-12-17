# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

{{- define "aimchart-ghds.release.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "aimchart-ghds.release.fullname" -}}
{{- $currentTime := now | date "20060102-1504" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- if ne .Release.Name "release-name" -}}
{{- include "aimchart-ghds.release.name" . }}-{{ .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- include "aimchart-ghds.release.name" . }}-{{ $currentTime | lower | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
The URL of this hallucination-detection service, for other charts to depend on.
Returns .Values.existingService if set, otherwise the in-cluster Service URL.
*/}}
{{- define "aimchart-ghds.url" -}}
{{- if .Values.existingService -}}
{{- $baseUrl := trimSuffix "/" .Values.existingService -}}
{{- if hasPrefix "http" $baseUrl -}}
{{- $baseUrl -}}
{{- else -}}
http://{{ $baseUrl }}
{{- end -}}
{{- else -}}
http://{{ include "aimchart-ghds.release.fullname" . }}:{{ .Values.port }}
{{- end -}}
{{- end -}}

{{/*
The LLM base URL the API container talks to: llm.existingService when set (a scheme and /v1 are added
if missing), otherwise the in-chart LLM Service. Fails when neither is available.
*/}}
{{- define "aimchart-ghds.llmUrl" -}}
{{- if .Values.llm.existingService -}}
{{- $base := trimSuffix "/" .Values.llm.existingService -}}
{{- if not (or (hasPrefix "http://" $base) (hasPrefix "https://" $base)) -}}
{{- $base = printf "http://%s" $base -}}
{{- end -}}
{{- if hasSuffix "/v1" $base -}}
{{- $base -}}
{{- else -}}
{{- $base -}}/v1
{{- end -}}
{{- else if .Values.llm.enabled -}}
http://{{ include "aimchart-ghds.release.fullname" . }}-llm:80/v1
{{- else -}}
{{- fail "llm.enabled is false and llm.existingService is empty: set llm.existingService to the external LLM's base URL, or set llm.enabled to true" -}}
{{- end -}}
{{- end -}}
