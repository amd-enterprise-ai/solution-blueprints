{{/*
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
*/}}

{{/*
Release name and fully qualified app name, shared with the other solution blueprints
(see solution-blueprints/_scaffold). Nothing here names the chart, so a rename only
touches Chart.yaml.
*/}}
{{- define "release.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/*
Capped at 48 characters rather than 63 because callers append component suffixes, the
longest being "-pipeline-stats"; the total has to stay within the 63-character name limit.
*/}}
{{- define "release.fullname" -}}
{{- $name := "" -}}
{{- if .Values.fullnameOverride -}}
{{- $name = .Values.fullnameOverride -}}
{{- else if ne .Release.Name "release-name" -}}
{{- $name = printf "%s-%s" (include "release.name" .) .Release.Name -}}
{{- else -}}
{{- $name = printf "%s-%s" (include "release.name" .) (now | date "20060102-1504") -}}
{{- end -}}
{{- $name | trunc 48 | trimSuffix "-" -}}
{{- end -}}

{{- define "release.labels" -}}
app.kubernetes.io/name: {{ include "release.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- with .Values.metadata.labels }}
{{ toYaml . }}
{{- end }}
{{- end -}}

{{/*
Name of the active platform (instinct|radeon).

global.platform is the only value both this chart and the LLM subchart read, so it keeps
the pipeline and the LLM on the same platform. This chart's own `platform` and the
subchart's `llm.platform` also select a platform, so rendering fails when either one
disagrees with global.platform. An unsupported platform fails too.
*/}}
{{- define "blueprint.platformName" -}}
{{- $global := .Values.global | default dict -}}
{{- $local := .Values.platform -}}
{{- if and $local $global.platform (ne (toString $local) (toString $global.platform)) -}}
{{- fail (printf "platform=%s conflicts with global.platform=%s. The LLM subchart does not see this chart's platform value, so set global.platform (it applies to this chart too) and leave platform unset." $local $global.platform) -}}
{{- end -}}
{{- $p := coalesce $local $global.platform "instinct" -}}
{{- if not (hasKey .Values.platformDefaults $p) -}}
{{- fail (printf "platform=%s is not supported; valid values are: %s" $p (keys .Values.platformDefaults | sortAlpha | join ", ")) -}}
{{- end -}}
{{- $llmPlatform := (.Values.llm | default dict).platform -}}
{{- if and $llmPlatform (ne (toString $llmPlatform) (toString $p)) -}}
{{- fail (printf "llm.platform=%s conflicts with platform %s, which the pipeline uses. The LLM subchart prefers llm.platform over global.platform, so set global.platform and leave llm.platform unset." $llmPlatform $p) -}}
{{- end -}}
{{- $p -}}
{{- end -}}

{{- define "blueprint.hsaOverride" -}}
{{- $pf := index .Values.platformDefaults (include "blueprint.platformName" .) -}}
{{- $pf.hsaOverrideGfxVersion | default "" -}}
{{- end -}}

{{- define "blueprint.decodeMode" -}}
{{- $pf := index .Values.platformDefaults (include "blueprint.platformName" .) -}}
{{- $pf.decodeMode | default "software" -}}
{{- end -}}

{{- define "blueprint.migraphxDisableMlir" -}}
{{- $pf := index .Values.platformDefaults (include "blueprint.platformName" .) -}}
{{- $pf.migraphxDisableMlir | default "0" -}}
{{- end -}}

{{/*
The subchart's template functions need their own chart context, which Helm does not expose
for a dependency, so it is rebuilt below. Chart.Name must equal the alias in Chart.yaml
("llm"). Each helper builds its own dict because routing one through toYaml/fromYaml would
flatten .Release.
*/}}

{{/* OpenAI-compatible base URL of the LLM, including the /v1 suffix. */}}
{{- define "blueprint.llmUrl" -}}
{{- $sub := dict "Values" (merge (dict) .Values.llm) "Release" .Release "Chart" (dict "Name" "llm") -}}
{{- include "aimchart-llm.url" $sub -}}
{{- end -}}

{{/*
Number of camera streams, shared by the publisher, the pipeline, the API and the
simulator. The publisher and the pipeline need at least one, so a count below one fails
here.
*/}}
{{- define "blueprint.streamCount" -}}
{{- $count := int .Values.streams.count -}}
{{- if lt $count 1 -}}
{{- fail (printf "streams.count=%d must be at least 1: the publisher and the pipeline need at least one stream." $count) -}}
{{- end -}}
{{- $count -}}
{{- end -}}

{{/*
GPU indices inside a pod are not host GPU indices: the device plugin renumbers the
devices it allocates to 0..N-1. Every GPU index the chart passes to the pipeline is
derived from the pod's own amd.com/gpu allocation, and an out-of-range override fails at
render time.
*/}}
{{- define "blueprint.pipelineGpuCount" -}}
{{- $limits := (.Values.pipeline.resources).limits | default dict -}}
{{- $count := int (index $limits "amd.com/gpu" | default 1) -}}
{{- if lt $count 1 -}}{{- $count = 1 -}}{{- end -}}
{{- $count -}}
{{- end -}}

{{/* Device indices the pipeline pod can address, e.g. "0,1" for a 2-GPU allocation. */}}
{{- define "blueprint.pipelineVisibleDevices" -}}
{{- $count := int (include "blueprint.pipelineGpuCount" .) -}}
{{- $indices := list -}}
{{- range $i := until $count -}}
{{- $indices = append $indices (printf "%d" $i) -}}
{{- end -}}
{{- join "," $indices -}}
{{- end -}}

{{/* Density worker device: the last allocated one unless gpu.dmcountId overrides it. */}}
{{- define "blueprint.densityGpuId" -}}
{{- $count := int (include "blueprint.pipelineGpuCount" .) -}}
{{- $override := .Values.gpu.dmcountId -}}
{{- if kindIs "invalid" $override -}}
{{- sub $count 1 -}}
{{- else -}}
{{- $index := int $override -}}
{{- if or (lt $index 0) (ge $index $count) -}}
{{- fail (printf "gpu.dmcountId=%d is outside the pipeline's amd.com/gpu allocation of %d device(s). The device plugin renumbers allocated GPUs to 0..%d, so set gpu.dmcountId within that range, raise pipeline.resources.limits.\"amd.com/gpu\", or leave gpu.dmcountId unset to use the last allocated device." $index $count (sub $count 1)) -}}
{{- end -}}
{{- $index -}}
{{- end -}}
{{- end -}}

{{/* First device used by the detector servers. */}}
{{- define "blueprint.detectorStartGpuId" -}}
{{- $count := int (include "blueprint.pipelineGpuCount" .) -}}
{{- $index := int (.Values.gpu.detectorId | default 0) -}}
{{- if or (lt $index 0) (ge $index $count) -}}
{{- fail (printf "gpu.detectorId=%d is outside the pipeline's amd.com/gpu allocation of %d device(s); valid indices are 0..%d." $index $count (sub $count 1)) -}}
{{- end -}}
{{- $index -}}
{{- end -}}

{{/*
Devices the detector servers spread across. The density worker owns the last device, so
detection takes the rest; with a single allocated GPU the two share it.
*/}}
{{- define "blueprint.detectorGpuCount" -}}
{{- $count := int (include "blueprint.pipelineGpuCount" .) -}}
{{- $density := int (include "blueprint.densityGpuId" .) -}}
{{- $start := int (include "blueprint.detectorStartGpuId" .) -}}
{{- $available := sub $count $start -}}
{{- if and (ge $density $start) (lt $density $count) -}}
{{- $available = sub $density $start -}}
{{- end -}}
{{- if lt $available 1 -}}{{- $available = 1 -}}{{- end -}}
{{- $available -}}
{{- end -}}

{{/*
Renders storageClassName only when a class is set. An explicit empty string means
"no dynamic provisioning" in Kubernetes, so the field has to be omitted instead to
fall through to the cluster's default StorageClass.
*/}}
{{- define "blueprint.storageClass" -}}
{{- with . -}}
storageClassName: {{ . }}
{{- end -}}
{{- end -}}

{{/*
Pod securityContext for the pods that request a GPU.

/dev/kfd and /dev/dri/render* are root-owned with mode 0660, and the owning group is
not consistent across node images: video (44) on some, render (109, 110, 992, 993) on
others. Kubernetes wants the numeric GID at admission time, so the group list is
configurable and the pipeline reports the GID it actually needs when the list is
wrong. gpu.runAsRoot is the fallback for a node whose GID is not listed, because root
opens the devices regardless of the owning group.

fsGroup is the group of the image's user (10001). A freshly provisioned volume is
root-owned on most storage, and this makes the stats and compile cache volumes writable
for that user.
*/}}
{{- define "blueprint.gpuPodSecurityContext" -}}
{{- if .Values.gpu.runAsRoot }}
runAsUser: 0
runAsGroup: 0
{{- end }}
fsGroup: 10001
fsGroupChangePolicy: OnRootMismatch
{{- with .Values.gpu.deviceGroups }}
supplementalGroups: {{- toYaml . | nindent 2 }}
{{- end }}
{{- end -}}

{{/* Access mode of the stats volume the pipeline and the API share. */}}
{{- define "blueprint.statsAccessMode" -}}
{{- $mode := .Values.pipeline.statsPersistence.accessMode -}}
{{- if not (has $mode (list "ReadWriteMany" "ReadWriteOnce")) -}}
{{- fail (printf "pipeline.statsPersistence.accessMode=%v must be ReadWriteMany or ReadWriteOnce: two pods mount the volume." $mode) -}}
{{- end -}}
{{- $mode -}}
{{- end -}}

{{/* The Secret the database, object-store and HLS credentials are read from. Rendering stops when it is unnamed. */}}
{{- define "blueprint.credentialsSecret" -}}
{{- if empty .Values.credentials.existingSecret -}}
{{- fail "credentials.existingSecret must name a Kubernetes Secret with the keys postgres-password, rustfs-access-key, rustfs-secret-key and hls-cdn-secret. See docs/README.md for how to create it." -}}
{{- end -}}
{{- .Values.credentials.existingSecret -}}
{{- end -}}

{{/*
Database URL for the API and simulator. The user and password are not interpolated here:
Kubernetes expands $(POSTGRES_USER) and $(POSTGRES_PASSWORD) from variables declared
earlier in the same container, so callers must set those two first, and the password never
appears in the rendered manifest.
*/}}
{{- define "blueprint.databaseUrl" -}}
{{- printf "postgresql://$(POSTGRES_USER):$(POSTGRES_PASSWORD)@%s-timescaledb:%v/%s" (include "release.fullname" .) .Values.postgres.port .Values.postgres.database -}}
{{- end -}}

{{/* POSTGRES_USER and POSTGRES_PASSWORD, which blueprint.databaseUrl expands; list them before it. */}}
{{- define "blueprint.databaseEnv" -}}
- { name: POSTGRES_USER, value: {{ .Values.postgres.user | quote }} }
- name: POSTGRES_PASSWORD
  valueFrom: { secretKeyRef: { name: {{ include "blueprint.credentialsSecret" . }}, key: postgres-password } }
{{- end -}}
