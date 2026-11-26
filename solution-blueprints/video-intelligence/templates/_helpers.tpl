# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

{{/*
Release name and fully qualified app name, shared with the other solution blueprints
(see solution-blueprints/_scaffold). Nothing here names the chart, so a rename only
touches Chart.yaml.
*/}}
{{- define "release.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- /*
Capped at 57 characters so the auxiliary "-track" and "-embed" suffixes keep Service
names and label values within the 63-character Kubernetes limit.
*/ -}}
{{- define "release.fullname" -}}
{{- $name := "" -}}
{{- if .Values.fullnameOverride -}}
{{- $name = .Values.fullnameOverride -}}
{{- else if ne .Release.Name "release-name" -}}
{{- $name = printf "%s-%s" (include "release.name" .) .Release.Name -}}
{{- else -}}
{{- $name = printf "%s-%s" (include "release.name" .) (now | date "20060102-1504") -}}
{{- end -}}
{{- $name | trunc 57 | trimSuffix "-" -}}
{{- end -}}

{{/*
Chart name and version as used by the chart label.
*/}}
{{- define "release.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "release.labels" -}}
helm.sh/chart: {{ include "release.chart" . }}
{{ include "release.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels used by the main app deployment and service.
*/}}
{{- define "release.selectorLabels" -}}
app: {{ include "release.fullname" . }}
{{- end }}

{{/*
Names of the in-chart auxiliary services (no aimchart exists for these yet).
*/}}
{{- define "blueprint.vlm.name" -}}{{ include "release.fullname" . }}-vlm{{- end }}
{{- define "blueprint.track.name" -}}{{ include "release.fullname" . }}-track{{- end }}
{{- define "blueprint.embed.name" -}}{{ include "release.fullname" . }}-embed{{- end }}

{{/*
Embedding base URLs. Both models are served by one pod on one GPU, so these differ only by
port. The app appends /v1/embeddings (and /health for readiness waits).
*/}}
{{- define "blueprint.embedText.url" -}}
http://{{ include "blueprint.embed.name" . }}:{{ .Values.embed.textPort }}
{{- end }}
{{- define "blueprint.embedImage.url" -}}
http://{{ include "blueprint.embed.name" . }}:{{ .Values.embed.imagePort }}
{{- end }}

{{/*
Environment variables for the application container.
Wires the LLM (aimchart-llm) and the vector DB (aimchart-chromadb) via their URL
template functions, and the in-chart VLM / embedding / tracking services by service name.
*/}}
{{- define "blueprint.container.env" -}}
- name: LLM_BASE_URL
  {{ $llm := dict "Values" (merge (dict) .Values.llm) "Release" .Release "Chart" (dict "Name" "llm") }}
  value: {{ include "aimchart-llm.url" $llm | quote }}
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
- name: CHROMA_URL
  {{ $cdb := dict "Values" (merge (dict) .Values.chromadb) "Release" .Release "Chart" (dict "Name" "chromadb") }}
  value: {{ include "aim-chromadb.url" $cdb | quote }}
- name: VLM_BASE_URL
  value: "http://{{ include "blueprint.vlm.name" . }}:{{ .Values.vlm.port }}/v1"
- name: VLM_MODEL
  value: {{ .Values.vlm.model | quote }}
- name: EMBED_TEXT_URL
  value: {{ include "blueprint.embedText.url" . | quote }}
- name: EMBED_TEXT_MODEL
  value: {{ .Values.embed.textModel | quote }}
- name: EMBED_IMAGE_URL
  value: {{ include "blueprint.embedImage.url" . | quote }}
- name: EMBED_IMAGE_MODEL
  value: {{ .Values.embed.imageModel | quote }}
- name: TRACK_URL
  value: "http://{{ include "blueprint.track.name" . }}:{{ .Values.track.port }}"
- name: APP_TITLE
  value: {{ index .Chart.Annotations "com.amd.aim.title" | quote }}
- name: DATA_DIR
  value: "/workload/data"
{{- $preload := compact (.Values.samples.preload | default list) }}
{{- if $preload }}
- name: SAMPLES_DIR
  value: "/workload/samples"
- name: SAMPLE_VIDEOS
  value: {{ join "," $preload | quote }}
{{- end }}
{{- range $key, $value := .Values.env_vars }}
- name: {{ $key }}
  value: {{ tpl $value $ | quote }}
{{- end }}
{{- end }}

{{/*
Container resources for the app.
*/}}
{{- define "blueprint.container.resources" -}}
{{- if .Values.resources }}
{{- toYaml .Values.resources }}
{{- else }}
{}
{{- end }}
{{- end }}

{{/*
Volume mounts: shared memory and the ephemeral working dir (videos, keyframes, SQLite).
*/}}
{{- define "blueprint.container.volumeMounts" -}}
- name: dshm
  mountPath: /dev/shm
- name: ephemeral-storage
  mountPath: /workload
{{- end }}

{{/*
Volumes backing the mounts above.
*/}}
{{- define "blueprint.container.volumes" -}}
- name: dshm
  emptyDir:
    medium: Memory
    sizeLimit: {{ .Values.storage.dshm.sizeLimit }}
- name: ephemeral-storage
  emptyDir:
    sizeLimit: {{ .Values.storage.ephemeral.quantity }}
{{- end }}

{{/* imagePullSecrets for the pods this chart defines (not the subcharts). */}}
{{- define "blueprint.imagePullSecrets" -}}
{{- with .Values.imagePullSecrets }}
imagePullSecrets:
{{- range . }}
  - name: {{ .name | quote }}
{{- end }}
{{- end }}
{{- end }}
