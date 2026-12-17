# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

{{/*
Release name helper.
*/}}
{{- define "release.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/*
Release fullname. Every resource this chart creates is prefixed with this.
Limited to 52 characters to leave room for Kubernetes suffixes.
*/}}
{{- define "release.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 52 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" (include "release.name" .) .Release.Name | trunc 52 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{/*
Fullname of the upstream semantic-router subchart.
Must stay identical to the upstream "semantic-router.fullname" helper.
*/}}
{{- define "vsr.fullname" -}}
{{- $vsrValues := .Values | toJson | fromJson | dig "semantic-router" dict -}}
{{- if $vsrValues.fullnameOverride -}}
{{- $vsrValues.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default "semantic-router" $vsrValues.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
Name of the upstream chart's router Service.
*/}}
{{- define "vsr.routerServiceName" -}}
{{- include "vsr.fullname" . -}}
{{- end -}}

{{/*
Name of the upstream chart's dashboard Service (port 8700).
*/}}
{{- define "vsr.dashboardServiceName" -}}
{{- printf "%s-dashboard" (include "vsr.fullname" .) -}}
{{- end -}}

{{/*
Endpoint (host:port) for one tier's AIM backend.
If <alias>.existingService is set, normalise and use it.
Otherwise derive the in-cluster aimchart-llm Service name from the release.
Takes a dict: { "alias": <string>, "Values": <root.Values>, "Release": <root.Release> }
*/}}
{{- define "vsr.tierEndpoint" -}}
{{- $cfg := index .Values .alias | default dict -}}
{{- $existing := "" -}}
{{- if $cfg.existingService -}}
  {{- $existing = $cfg.existingService | toString | trimSuffix "/" | trimSuffix "/v1" | trimSuffix "/" -}}
{{- end -}}
{{- if $existing -}}
  {{- $hostport := $existing | trimPrefix "https://" | trimPrefix "http://" -}}
  {{- if not (contains ":" $hostport) -}}
    {{- printf "%s:%s" $hostport (ternary "443" "80" (hasPrefix "https://" $existing)) -}}
  {{- else -}}
    {{- $hostport -}}
  {{- end -}}
{{- else -}}
  {{- printf "%s-%s.%s.svc.cluster.local:80" .alias .Release.Name .Release.Namespace -}}
{{- end -}}
{{- end -}}

{{/*
Protocol for a tier's backend ("http" or "https").
*/}}
{{- define "vsr.tierProtocol" -}}
{{- $cfg := index .Values .alias | default dict -}}
{{- if and $cfg.existingService (hasPrefix "https://" ($cfg.existingService | toString)) -}}
https
{{- else -}}
http
{{- end -}}
{{- end -}}

{{/*
Model ID for a tier. When <alias>.modelId is set, use it verbatim.
Otherwise use the HuggingFace ID from the catalog model entry.
*/}}
{{- define "vsr.tierModelId" -}}
{{- $cfg := index .Values .alias | default dict -}}
{{- if and $cfg.modelId (ne ($cfg.modelId | toString) "") -}}
{{- $cfg.modelId | toString -}}
{{- else -}}
{{- $modelName := $cfg.model | default "" | toString -}}
{{- $models := .Values.global.models | default dict -}}
{{- $entry := index $models $modelName | default dict -}}
{{- $entry.huggingFaceId | default $modelName -}}
{{- end -}}
{{- end -}}

{{/*
Common labels.
*/}}
{{- define "vsr.labels" -}}
app.kubernetes.io/name: {{ include "release.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: Helm
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end -}}

{{/*
Override semantic-router.effectiveConfig to inject dynamic providers.

This template shadows the upstream chart's helper of the same name. It is called
from within the semantic-router subchart's templates (configmap.yaml, deployment.yaml,
_helpers.tpl). In that context `.` is the subchart's template context:
  .Values   = values under semantic-router: in the parent values.yaml
  .Release  = same Release object as the parent (Release.Name, Release.Namespace)

On upgrade the upstream chart's liveConfig helper reads the live ConfigMap from the
cluster (using `lookup`). If present and the applyValuesRevision has not changed, it
returns the live content verbatim — preserving any edits the dashboard made.
On fresh install (or when the revision changes) we generate the providers dynamically
from the release name so the AIM service addresses are always correct.
*/}}
{{- define "semantic-router.effectiveConfig" -}}
{{- /* 1. On upgrade, return the live ConfigMap content (preserves dashboard edits). */ -}}
{{- $liveConfig := include "semantic-router.liveConfig" . -}}
{{- if ne (trim $liveConfig) "" -}}
{{-   $parsed := fromYaml $liveConfig -}}
{{-   if hasKey $parsed "Error" -}}
{{-     fail "the live Router ConfigMap contains invalid YAML; correct it or change configMap.applyValuesRevision to replace it explicitly" -}}
{{-   end -}}
{{-   toYaml $parsed -}}
{{- else -}}
{{- /* 2. Fresh install: generate providers dynamically from the release name. */ -}}
{{- /* Convert chartutil.Values to a plain map so standard dict functions work. */ -}}
{{-   $vals := $.Values | toJson | fromJson -}}
{{-   $config := deepCopy .Values.config -}}
{{-   $tierModelIds := index $vals "_tierModelIds" | default dict -}}
{{-   $models := list -}}
{{- /* The router forwards requests itself, so each backend_ref needs `provider` and the
     real endpoint. The subchart cannot see <alias>.existingService, so it reads the
     copy in _tierEndpoints; validate.yaml checks that the two match. config.listeners
     keeps the upstream default (port 8899). */ -}}
{{-   $tierEndpoints := index $vals "_tierEndpoints" | default dict -}}
{{- /* Per-tier thinking control, written as providers.models[].reasoning. A tier
     with no entry stays a pass-through model: the router does not synthesize
     reasoning controls for it. */ -}}
{{-   $tierReasoning := index $vals "_tierReasoning" | default dict -}}
{{-   range $alias := list "general" "medium" "large" -}}
{{-     $tierCfg := dict "existingService" (index $tierEndpoints $alias | default "") -}}
{{-     $tierCtx := dict "alias" $alias "Values" (dict $alias $tierCfg) "Release" $.Release -}}
{{-     $endpoint := include "vsr.tierEndpoint" $tierCtx -}}
{{-     $protocol := include "vsr.tierProtocol" $tierCtx -}}
{{-     $modelId := index $tierModelIds $alias | default $alias -}}
{{-     $ref := dict
            "name" (printf "%s-primary" $alias)
            "endpoint" $endpoint
            "protocol" $protocol
            "provider" "vllm"
            "weight" 100 -}}
{{-     $entry := dict
            "name" $alias
            "provider_model_id" $modelId
            "api_format" "openai"
            "backend_refs" (list $ref) -}}
{{-     $reasoning := index $tierReasoning $alias -}}
{{-     if $reasoning -}}
{{-       $_ := set $entry "reasoning" $reasoning -}}
{{-     end -}}
{{-     $models = append $models $entry -}}
{{-   end -}}
{{-   $providers := dict
          "defaults" (dict "model" "general")
          "models" $models -}}
{{-   $_ := set $config "providers" $providers -}}
{{-   toYaml $config -}}
{{- end -}}
{{- end -}}
