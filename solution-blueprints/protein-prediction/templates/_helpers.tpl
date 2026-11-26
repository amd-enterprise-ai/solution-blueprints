# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

{{- define "release.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "release.fullname" -}}
{{- $currentTime := now | date "20060102-1504" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- if ne .Release.Name "release-name" -}}
{{- include "release.name" . }}-{{ .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- include "release.name" . }}-{{ $currentTime | lower | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "protein-prediction.inferenceUrl" -}}
{{- if .Values.inference.existingService -}}
{{- if hasPrefix "http" (toString .Values.inference.existingService) -}}
{{- .Values.inference.existingService -}}
{{- else -}}
http://{{ .Values.inference.existingService }}:{{ .Values.inference.port }}
{{- end -}}
{{- else -}}
http://{{ include "release.fullname" . }}-inference:{{ .Values.inference.port }}
{{- end -}}
{{- end -}}
