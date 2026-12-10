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
{{- if ne .Release.Name "release-name" -}}
{{- include "release.name" . }}-{{ .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- include "release.name" . }}-{{ $currentTime | lower | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
Every component suffix this chart appends to the fullname. The list exists so
cofolding.componentName can measure the LONGEST suffix and reserve room for it.
Add a new suffix here before you use it, or the helper fails with a clear error.
*/}}
{{- define "cofolding.componentSuffixes" -}}
agent boltz posebusters interaction-profiler admet retrodmta mcp-config bootstrap llm shared agent-state boltz-cache ui
{{- end -}}

{{/*
Name of one component's resources: <fullname>-<component>.

Kubernetes object names are limited to 63 characters. The naive
`printf "%s-%s" fullname component | trunc 63` truncates the COMPONENT away,
because the fullname already starts with "aimsb-cofolding-agent-" (22 chars):
a 40-character release name made all 12 objects collapse onto one name, so the
Deployments, Services and PVCs all fought over it.

So the FULLNAME is truncated instead, and the component suffix always survives.
The budget is the same for every component - it reserves room for the LONGEST
suffix in cofolding.componentSuffixes - so every object in one release keeps the
same prefix and the names stay mutually consistent. Every name, label, selector,
Service and PVC in this chart goes through this helper, so they can never drift
apart.

Usage: include "cofolding.componentName" (dict "root" $ "component" "boltz")
*/}}
{{- define "cofolding.componentName" -}}
{{- $root := .root -}}
{{- $component := .component -}}
{{- $suffixes := splitList " " (trim (include "cofolding.componentSuffixes" $root)) -}}
{{- if not (has $component $suffixes) -}}
{{- fail (printf "cofolding.componentName: unknown component %q. Add it to the cofolding.componentSuffixes list in templates/_helpers.tpl so the name budget can account for it." $component) -}}
{{- end -}}
{{- $longest := 0 -}}
{{- range $suffixes -}}
{{- if gt (len .) $longest -}}{{- $longest = len . -}}{{- end -}}
{{- end -}}
{{- $budget := int (sub 63 (add $longest 1)) -}}
{{/*
Guard 1: an explicit fullnameOverride must fit the budget on its own. Silently
cutting a name the operator chose is worse than refusing it.
*/}}
{{- if $root.Values.fullnameOverride -}}
{{- if gt (len $root.Values.fullnameOverride) $budget -}}
{{- fail (printf "fullnameOverride %q is %d characters. This chart appends a component suffix of up to %d characters, so fullnameOverride must be at most %d characters to keep every object name inside the 63-character Kubernetes limit." $root.Values.fullnameOverride (len $root.Values.fullnameOverride) $longest $budget) -}}
{{- end -}}
{{- end -}}
{{/*
Guard 2: the chart-name part (nameOverride, or the chart name) plus its dash must
leave at least one character for the release name. Otherwise truncation deletes
the release identity completely and EVERY release in the namespace renders the
same object names.
*/}}
{{- $base := include "release.name" $root -}}
{{- if and (not $root.Values.fullnameOverride) (gt (add (len $base) 2) $budget) -}}
{{- fail (printf "The name prefix %q is %d characters, which leaves no room for the release name inside the %d-character budget (63 minus the longest component suffix, %d, and its dash). Shorten nameOverride, or set fullnameOverride to a name of at most %d characters." $base (len $base) $budget $longest $budget) -}}
{{- end -}}
{{/*
Guard 3: Helm itself refuses a release name longer than 53 characters and stops
before any template is rendered, so this only fires when the chart is rendered
through something that skips that check.
*/}}
{{- if gt (len $root.Release.Name) 53 -}}
{{- fail (printf "Release name %q is %d characters. Helm allows at most 53. Install with a shorter release name, or set fullnameOverride to a name of at most %d characters." $root.Release.Name (len $root.Release.Name) $budget) -}}
{{- end -}}
{{/*
Inside those guards the release name may still be truncated: the budget keeps
only the leading characters of the fullname. Two releases whose names share
that prefix, in the same namespace, would still collide - use distinct leading
characters, or fullnameOverride, when release names are long.
*/}}
{{- $fullname := include "release.fullname" $root -}}
{{- $prefix := $fullname | trunc $budget | trimSuffix "-" -}}
{{- printf "%s-%s" $prefix $component -}}
{{- end -}}

{{/*
Port the process inside one component's container listens on.

This is a CHART CONSTANT, not a value. Every image hard-codes its port in its
Dockerfile CMD (see each services/<name>/Dockerfile) and reads no environment
variable for it,
so a configurable port only moved containerPort/targetPort while the process
stayed put and the startup probe then failed. The Deployment containerPort, the
Service targetPort and the interaction-profiler `--port` argument all read this
one helper, so they cannot drift.

Usage: include "cofolding.containerPort" (dict "component" "boltz")
*/}}
{{- define "cofolding.containerPort" -}}
{{- $ports := dict
      "boltz" 8080
      "posebusters" 8080
      "interaction-profiler" 8080
      "admet" 8084
      "retrodmta" 8085
      "agent" 8000
      "ui" 8080
-}}
{{- if not (hasKey $ports .component) -}}
{{- fail (printf "cofolding.containerPort: no port is defined for component %q. Add it to the map in templates/_helpers.tpl, matching the CMD in that component's Dockerfile." .component) -}}
{{- end -}}
{{- index $ports .component -}}
{{- end -}}

{{/*
Full image reference for a component this blueprint builds itself.
Usage: include "cofolding.image" (dict "root" $ "repository" $.Values.boltz.repository)
*/}}
{{- define "cofolding.image" -}}
{{- $tag := .root.Values.images.tag | default .root.Chart.Version -}}
{{- printf "%s%s:%s" .root.Values.images.registry .repository $tag -}}
{{- end -}}

{{/*
Selector labels for one component. Kept minimal because a Deployment selector is
immutable once the Deployment exists.
Usage: include "cofolding.selectorLabels" (dict "root" $ "component" "boltz")
*/}}
{{- define "cofolding.selectorLabels" -}}
app: {{ include "cofolding.componentName" . }}
{{- end -}}

{{/*
Full label set for one component.
Usage: include "cofolding.labels" (dict "root" $ "component" "boltz")
*/}}
{{- define "cofolding.labels" -}}
{{ include "cofolding.selectorLabels" . }}
app.kubernetes.io/name: {{ include "release.name" .root }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
app.kubernetes.io/component: {{ .component }}
{{- range $key, $value := .root.Values.metadata.labels }}
{{ $key }}: {{ $value | quote }}
{{- end }}
{{- end -}}

{{/*
In-cluster URL of one component's Service. Every Service in this chart listens on
port 80, so no port suffix is needed.
Usage: include "cofolding.serviceUrl" (dict "root" $ "component" "boltz")
*/}}
{{- define "cofolding.serviceUrl" -}}
http://{{ include "cofolding.componentName" . }}
{{- end -}}

{{/*
Pull secrets block, rendered only when the user configured any.
*/}}
{{- define "cofolding.imagePullSecrets" -}}
{{- if .Values.imagePullSecrets }}
imagePullSecrets:
{{- toYaml .Values.imagePullSecrets | nindent 2 }}
{{- end }}
{{- end -}}

{{/*
Resource block for one component.

Accepts either an explicit `resources` map (with requests/limits) or the
gpus / memory_per_gpu / cpu_per_gpu triple. `gpus` is always honoured and is
emitted as amd.com/gpu in BOTH requests and limits, because the Kubernetes device
plugin needs an extended resource to be requested and limited at the same value.
The key is omitted entirely when gpus is 0.

Usage: include "cofolding.resources" .Values.boltz
*/}}
{{- define "cofolding.resources" -}}
{{- $gpus := int (default 0 .gpus) -}}
{{- if .resources -}}
requests:
  {{- toYaml (default dict .resources.requests) | nindent 2 }}
  {{- if $gpus }}
  amd.com/gpu: "{{ $gpus }}"
  {{- end }}
limits:
  {{- toYaml (default dict .resources.limits) | nindent 2 }}
  {{- if $gpus }}
  amd.com/gpu: "{{ $gpus }}"
  {{- end }}
{{- else -}}
{{- $memory := max (mul $gpus (default 4 .memory_per_gpu)) 4 -}}
{{- $cpu := max (mul $gpus (default 1 .cpu_per_gpu)) 1 -}}
requests:
  memory: "{{ $memory }}Gi"
  cpu: "{{ $cpu }}"
  {{- if $gpus }}
  amd.com/gpu: "{{ $gpus }}"
  {{- end }}
limits:
  memory: "{{ $memory }}Gi"
  cpu: "{{ $cpu }}"
  {{- if $gpus }}
  amd.com/gpu: "{{ $gpus }}"
  {{- end }}
{{- end -}}
{{- end -}}

{{/*
Claim name for one of the three volumes, honouring storage.<key>.existingClaim.
Usage: include "cofolding.claimName" (dict "root" $ "key" "shared" "suffix" "shared")
*/}}
{{- define "cofolding.claimName" -}}
{{- $cfg := index .root.Values.storage .key -}}
{{- if $cfg.existingClaim -}}
{{- $cfg.existingClaim -}}
{{- else -}}
{{- include "cofolding.componentName" (dict "root" .root "component" .suffix) -}}
{{- end -}}
{{- end -}}

{{/*
Plain-text LLM API key to store in the chart-created Secret, or "" when the key
comes from a Secret reference or is not set. Mirrors the order in which
cofolding.agentEnv resolves REINVENT4_AGENT_API_KEY.
*/}}
{{- define "cofolding.llmApiKeyValue" -}}
{{- if .Values.agent.apiKeySecretRef -}}
{{- else if .Values.agent.apiKey -}}
{{- .Values.agent.apiKey -}}
{{- else if .Values.llm.apiKeySecretRef -}}
{{- else if .Values.llm.apiKey -}}
{{- .Values.llm.apiKey -}}
{{- end -}}
{{- end -}}

{{/*
"true" when the shared volume can be mounted read-write by pods on several nodes
(ReadWriteMany). With ReadWriteOnce the pods that share it must run on the node
of the agent pod. Call with the shared accessModes list; an empty list means the
ReadWriteOnce default.
*/}}
{{- define "cofolding.multiNodeAccess" -}}
{{- if has "ReadWriteMany" (. | default list) -}}true{{- else -}}false{{- end -}}
{{- end -}}

{{/*
podAffinity for the pods that mount the shared claim but are not the agent.
Renders nothing when the claim is ReadWriteMany. The agent pod carries the same
`app` label with and without kaiwo.enabled.
*/}}
{{- define "cofolding.sharedVolumeAffinity" -}}
{{- if ne (include "cofolding.multiNodeAccess" .Values.storage.shared.accessModes) "true" -}}
affinity:
  podAffinity:
    requiredDuringSchedulingIgnoredDuringExecution:
      - labelSelector:
          matchLabels:
            {{- include "cofolding.selectorLabels" (dict "root" . "component" "agent") | nindent 12 }}
        topologyKey: kubernetes.io/hostname
{{- end -}}
{{- end -}}

{{/*
Environment for the agent container.

REINVENT4_AGENT_BASE_URL comes from the aimchart-llm subchart helper, which
returns a URL that ends in /v1 and resolves llm.existingService on its own. That
is why the dependency in Chart.yaml carries no `condition:`.
*/}}
{{- define "cofolding.agentEnv" -}}
- name: REINVENT4_MCP_CONFIG
  value: /app/config/reinvent4_mcp_config.yaml
- name: REINVENT4_AGENT_BACKEND
  value: {{ .Values.agent.backend | quote }}
- name: REINVENT4_AGENT_MODEL
  value: {{ .Values.agent.model | quote }}
{{- $sub := dict
      "Values" (merge (dict) .Values.llm)
      "Release" .Release
      "Chart" (dict "Name" "llm")
}}
- name: REINVENT4_AGENT_BASE_URL
  value: {{ include "aimchart-llm.url" $sub | quote }}
- name: REINVENT4_AGENT_NO_VERIFY_SSL
  value: {{ .Values.agent.noVerifySSL | quote }}
- name: REINVENT4_AGENT_MULTI_AGENT
  value: {{ .Values.agent.multiAgent | quote }}
- name: REINVENT4_AGENT_LOG_DIR
  value: {{ .Values.agent.logDir | quote }}
{{- if .Values.agent.apiKeySecretRef }}
- name: REINVENT4_AGENT_API_KEY
  valueFrom:
    secretKeyRef:
      name: {{ .Values.agent.apiKeySecretRef.name }}
      key: {{ .Values.agent.apiKeySecretRef.key }}
{{- else if .Values.agent.apiKey }}
- name: REINVENT4_AGENT_API_KEY
  valueFrom:
    secretKeyRef:
      name: {{ include "cofolding.componentName" (dict "root" . "component" "llm") }}
      key: api-key
{{- else if .Values.llm.apiKeySecretRef }}
- name: REINVENT4_AGENT_API_KEY
  valueFrom:
    secretKeyRef:
      name: {{ .Values.llm.apiKeySecretRef.name }}
      key: {{ .Values.llm.apiKeySecretRef.key }}
{{- else if .Values.llm.apiKey }}
- name: REINVENT4_AGENT_API_KEY
  valueFrom:
    secretKeyRef:
      name: {{ include "cofolding.componentName" (dict "root" . "component" "llm") }}
      key: api-key
{{- else }}
{{- /*
The in-cluster AIM endpoint deployed by the aimchart-llm subchart accepts any
token, but the OpenAI client inside the agent refuses to start without a
non-empty API key. Emit a placeholder so the default install can open a session.
*/}}
- name: REINVENT4_AGENT_API_KEY
  value: "not-required"
{{- end }}
{{- range $key, $value := .Values.agent.extraEnv }}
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
