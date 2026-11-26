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

# Build a service name for a component
{{- define "release.componentName" -}}
{{- $root := index . "root" -}}
{{- $name := index . "name" -}}
{{- printf "%s-%s" (include "release.fullname" $root) $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}

# Container environment variables helper with tpl rendering
{{- define "container.env" -}}
{{- $root := .root -}}
{{- range $key, $value := .env }}
{{- if or (typeIs "string" $value) (kindIs "int" $value) (kindIs "float64" $value) (kindIs "bool" $value) }}
- name: {{ $key }}
  value: {{ tpl (printf "%v" $value) $root | quote }}
{{- else if and (kindIs "map" $value) (hasKey $value "name") (hasKey $value "key") }}
- name: {{ $key }}
  valueFrom:
    secretKeyRef:
      name: {{ $value.name }}
      key: {{ $value.key }}
{{- else }}
{{- fail (printf "env %s must be string/number/bool or secretKeyRef" $key) }}
{{- end }}
{{- end }}
{{- end -}}

# Container volume mounts helper. The /workload scratch volume is opt-in
# per service (`.workload`) -- most application pods here need no scratch
# space, so it isn't mounted unless a service actually asks for it.
{{- define "container.volumeMounts" -}}
{{- if .workload }}
- mountPath: /workload
  name: ephemeral-storage
{{- end }}
- mountPath: /dev/shm
  name: dshm
{{- end -}}

# Container volumes helper. See container.volumeMounts above for `.workload`.
{{- define "container.volumes" -}}
{{- $root := .root -}}
{{- if .workload }}
{{- if $root.Values.storage.ephemeral.storageClassName -}}
- ephemeral:
    volumeClaimTemplate:
      spec:
        {{- if $root.Values.storage.ephemeral.accessModes }}
        accessModes: {{ $root.Values.storage.ephemeral.accessModes }}
        {{- else }}
        accessModes:
          - ReadWriteOnce
        {{- end }}
        resources:
          requests:
            storage: {{ $root.Values.storage.ephemeral.quantity }}
        storageClassName: {{ $root.Values.storage.ephemeral.storageClassName }}
  name: ephemeral-storage
{{- else }}
- emptyDir:
    sizeLimit: {{ $root.Values.storage.ephemeral.quantity }}
  name: ephemeral-storage
{{- end }}
{{- end }}
- emptyDir:
    medium: Memory
    sizeLimit: {{ $root.Values.storage.dshm.sizeLimit }}
  name: dshm
{{- if .extraVolumes }}
{{ toYaml .extraVolumes | nindent 0 }}
{{- end }}
{{- end -}}

# Resolves the internal base URL for every GPU / vector-store subchart used by
# the retail blueprint. Each subchart exposes its own "<chart>.url" helper.
{{- define "retail.serviceUrls" -}}
{{- $ := .root -}}
llm:       {{ include "aimchart-llm.url"      (dict "Values" $.Values.llm       "Release" $.Release "Chart" (dict "Name" "llm"))       | trim | quote }}
vlm:       {{ include "aimchart-llm.url"      (dict "Values" $.Values.vlm       "Release" $.Release "Chart" (dict "Name" "vlm"))       | trim | quote }}
chromadb:  {{ include "aim-chromadb.url"      (dict "Values" $.Values.chromadb  "Release" $.Release "Chart" (dict "Name" "chromadb"))  | trim | quote }}
embedding: {{ include "aim-embedding.url"     (dict "Values" $.Values.embedding "Release" $.Release "Chart" (dict "Name" "embedding")) | trim | quote }}
clip:      {{ include "aim-embedding.url"     (dict "Values" $.Values.clip      "Release" $.Release "Chart" (dict "Name" "clip"))      | trim | quote }}
{{- end -}}

{{- define "retail.waitHttp" -}}
- name: wait-for-{{ .name }}
  image: curlimages/curl:8.18.0
  command: ["sh", "-c"]
  args:
    - |
      echo "Waiting for {{ .name }} ({{ .url }})..."
      until curl -s -f -o /dev/null "{{ .url }}"; do sleep 5; done
      echo "{{ .name }} is up"
{{- end -}}

{{- define "retail.waitTcp" -}}
- name: wait-for-{{ .name }}
  image: busybox:1.36
  command: ["sh", "-c"]
  args:
    - |
      echo "Waiting for {{ .name }} ({{ .host }}:{{ .port }})..."
      until nc -z {{ .host }} {{ .port }}; do sleep {{ .interval | default 5 }}; done
      echo "{{ .name }} is up"
{{- end -}}
