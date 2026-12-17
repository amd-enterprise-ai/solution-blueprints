# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Release name helper
{{- define "release.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

# Release fullname helper
{{- define "release.fullname" -}}
{{- $currentTime := now | date "20060102-1504" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $suffix := ternary .Release.Name ($currentTime | lower) (ne .Release.Name "release-name") -}}
{{- printf "%s-%s" (include "release.name" .) $suffix | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

# "true" when the app pod gets its own GPU for rendering (render.gpu: auto = only on Radeon), else empty.
{{- define "render.gpu" -}}
{{- $gpu := toString .Values.render.gpu -}}
{{- if eq $gpu "auto" -}}
{{- if eq (toString .Values.global.platform) "radeon" }}true{{ end -}}
{{- else if eq $gpu "true" -}}
true
{{- end -}}
{{- end -}}

# Container environment variables helper: title, scene config, the vision-language model (llm subchart or
# llm.existingService) and extra env_vars (plain strings or { name, key } Secret references).
{{- define "container.env" -}}
- name: APP_TITLE
  value: {{ index .Chart.Annotations "com.amd.aim.title" | quote }}
{{- if .Values.sim.config }}
- name: RESTOCK_CONFIG
  value: /etc/restock/restock.toml
{{- end }}
{{- if .Values.llm.enabled }}
- name: LLM_BASE_URL
  {{- /* Build a context with the llm values; .Chart.Name must match the dependency alias. */}}
  {{- $sub := dict "Values" (merge (dict) .Values.llm) "Release" .Release "Chart" (dict "Name" "llm") }}
  value: {{ include "aimchart-llm.url" $sub | quote }}
{{- if .Values.llm.model }}
- name: LLM_MODEL
  value: {{ .Values.llm.model | quote }}
{{- end }}
{{- if .Values.llm.apiKeySecretRef }}
- name: LLM_API_KEY
  valueFrom:
    secretKeyRef:
      name: {{ .Values.llm.apiKeySecretRef.name }}
      key: {{ .Values.llm.apiKeySecretRef.key }}
{{- else if .Values.llm.apiKey }}
- name: LLM_API_KEY
  value: {{ .Values.llm.apiKey | quote }}
{{- end }}
{{- end }}
{{- range $key, $value := .Values.env_vars }}
{{- if (typeIs "string" $value) }}
- name: {{ $key }}
  value: {{ $value | quote }}
{{- else }}
- name: {{ $key }}
  valueFrom:
    secretKeyRef:
      name: {{ $value.name }}
      key: {{ $value.key }}
{{- end }}
{{- end }}
{{- end -}}
