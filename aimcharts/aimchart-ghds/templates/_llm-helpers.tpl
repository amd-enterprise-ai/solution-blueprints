# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# create a filled in version of .Values with the platform-specific values
# .Values.llm.platform takes priority over .Values.global.platform
{{- define "aimchart-ghds.llm.platformValues" -}}
{{- $global := .Values.global | default dict -}}
{{- $p := coalesce .Values.llm.platform $global.platform "instinct" -}}
{{- mergeOverwrite (index .Values.llm.platformDefaults $p | deepCopy) (deepCopy .Values.llm) | toYaml -}}
{{- end -}}

# Release fullname helper: the in-chart LLM's resource name, passed in as .Values.releaseFullname.
{{- define "aimchart-ghds.llm.release.fullname" -}}
{{- .Values.releaseFullname -}}
{{- end -}}

# Configmap name helper
{{- define "aimchart-ghds.llm.configmap.name" -}}
{{- print .Values.releaseFullname "-custom-profiles" | trunc 63 }}
{{- end -}}

# Container resources helper:
# 1. if .Values.resources is explicitly defined, use that
# 2. gpus != 0; set cpu and memory dynamically based on .Values.cpu_per_gpu and .Values.memory_per_gpu.
# 3. gpus == 0; set cpu and memory from .Values.cpus and .Values.memory.
{{- define "aimchart-ghds.llm.container.resources" -}}
{{- if .Values.resources -}}
{{- toYaml .Values.resources -}}
{{- else -}}
{{- if .Values.gpus }}
requests:
  memory: "{{ max (mul .Values.gpus .Values.memory_per_gpu) 4 }}Gi"
  cpu: "{{ max (mul .Values.gpus .Values.cpu_per_gpu) 1 }}"
  amd.com/gpu: "{{ .Values.gpus }}"
limits:
  memory: "{{ max (mul .Values.gpus .Values.memory_per_gpu) 4 }}Gi"
  cpu: "{{ max (mul .Values.gpus .Values.cpu_per_gpu) 1 }}"
  amd.com/gpu: "{{ .Values.gpus }}"
{{- else -}}
requests:
  memory: "{{ .Values.memory }}Gi"
  cpu: "{{ .Values.cpus }}"
limits:
  memory: "{{ .Values.memory }}Gi"
  cpu: "{{ .Values.cpus }}"
{{- end -}}
{{- end -}}
{{- end -}}

# Container environment variables helper
{{- define "aimchart-ghds.llm.container.env" -}}
{{- range $key, $value := .Values.env_vars }}
{{- if (typeIs "string" $value) }}
- name: {{ $key }}
  value: {{ $value | quote }}
{{- else if and $value (kindIs "map" $value) (hasKey $value "name") (hasKey $value "key") }}
- name: {{ $key }}
  valueFrom:
    secretKeyRef:
      name: {{ $value.name }}
      key: {{ $value.key }}
{{- else }}
- name: {{ $key }}
  value: {{ $value | toString | quote }}
{{- end }}
{{- end }}
{{- end -}}

# Container volume mounts helper
{{- define "aimchart-ghds.llm.container.volumeMounts" -}}
- mountPath: /workload
  name: ephemeral-storage
- mountPath: /dev/shm
  name: dshm
{{ if .Values.customProfiles -}}
- mountPath: /workspace/aim-runtime/profiles/custom
  readOnly: true
  name: custom-profiles
{{- end }}
{{- end -}}

# Container volumes helper
{{- define "aimchart-ghds.llm.container.volumes" -}}
{{- if .Values.storage.ephemeral.storageClassName -}}
- ephemeral:
    volumeClaimTemplate:
      spec:
        {{- if .Values.storage.ephemeral.accessModes }}
        accessModes: {{ .Values.storage.ephemeral.accessModes }}
        {{- else }}
        accessModes:
          - ReadWriteOnce
        {{- end }}
        resources:
          requests:
            storage: {{ .Values.storage.ephemeral.quantity }}
        storageClassName: {{ .Values.storage.ephemeral.storageClassName }}
  name: ephemeral-storage
{{- else }}
- emptyDir:
    sizeLimit: {{ .Values.storage.ephemeral.quantity }}
  name: ephemeral-storage
{{- end }}
- emptyDir:
    medium: Memory
    sizeLimit: {{ .Values.storage.dshm.sizeLimit }}
  name: dshm
{{ if .Values.customProfiles -}}
- name: custom-profiles
  configMap:
    name: {{ include "aimchart-ghds.llm.configmap.name" . }}
{{- end }}
{{- end -}}
