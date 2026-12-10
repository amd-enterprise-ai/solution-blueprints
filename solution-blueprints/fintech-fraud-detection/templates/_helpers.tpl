# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

{{/*
Base name: <release>-aimsb-fintech-fraud-detection
*/}}
{{- define "fintech.complexName" -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}-aimsb-fintech-fraud-detection
{{- end -}}

{{/*
Image pull secrets block
*/}}
{{- define "fintech.imagePullSecrets" -}}
{{- if .Values.imagePullSecrets }}
imagePullSecrets:
  {{- range .Values.imagePullSecrets }}
  - name: {{ .name | quote }}
  {{- end }}
{{- end }}
{{- end -}}

{{/*
Resources for a model service. Adds the amd.com/gpu request and limit only when
gpu.enabled is set.
Call as: include "fintech.modelResources" (dict "resources" .Values.resources.models "root" .)
*/}}
{{- define "fintech.modelResources" -}}
{{- $res := deepCopy .resources -}}
{{- if .root.Values.gpu.enabled -}}
{{- $_ := set $res "requests" (merge (dict "amd.com/gpu" "1") (default dict $res.requests)) -}}
{{- $_ := set $res "limits" (merge (dict "amd.com/gpu" "1") (default dict $res.limits)) -}}
{{- end -}}
{{- toYaml $res -}}
{{- end -}}

{{/*
HF_TOKEN env entry for the artifact-download initContainers. Optional: a missing
Secret leaves the variable unset.
*/}}
{{- define "fintech.hfTokenEnv" -}}
- name: HF_TOKEN
  valueFrom:
    secretKeyRef:
      name: {{ .Values.hfSecret.name }}
      key: {{ .Values.hfSecret.key }}
      optional: true
{{- end -}}

{{/*
Common labels
*/}}
{{- define "fintech.labels" -}}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end -}}

{{/*
In-cluster service URLs
*/}}
{{- define "fintech.backendUrl" -}}
http://{{ include "fintech.complexName" . }}-backend:{{ .Values.ports.backend }}
{{- end -}}

{{- define "fintech.middlewareUrl" -}}
http://{{ include "fintech.complexName" . }}-middleware:{{ .Values.ports.middleware }}
{{- end -}}

{{- define "fintech.modelsUrl" -}}
http://{{ include "fintech.complexName" . }}-models:{{ .Values.ports.models }}
{{- end -}}


{{- define "release.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "release.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- if ne .Release.Name "release-name" -}}
{{- include "release.name" . }}-{{ .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- include "release.name" . | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}
