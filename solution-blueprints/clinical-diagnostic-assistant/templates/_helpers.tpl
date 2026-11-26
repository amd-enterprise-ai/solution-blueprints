{{/*
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
*/}}

{{/*
Expand the name of the chart.
*/}}
{{- define "clinical-diagnostic-assistant.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{/*
Create a default fully qualified app name: aimsb-cda-<release>.
Uses "aimsb-cda" rather than the 35-char chart name so that resource names
keep the full release name within the 63-char limit on Service and Job names.
*/}}
{{- define "clinical-diagnostic-assistant.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default "aimsb-cda" .Values.nameOverride -}}
{{- if ne .Release.Name "release-name" -}}
{{- printf "%s-%s" $name .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{/*
Common labels applied to all resources.
*/}}
{{- define "clinical-diagnostic-assistant.labels" -}}
app.kubernetes.io/name: {{ include "clinical-diagnostic-assistant.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{/*
Image pull secrets block
*/}}
{{- define "clinical-diagnostic-assistant.imagePullSecrets" -}}
{{- if .Values.imagePullSecrets }}
imagePullSecrets:
  {{- toYaml .Values.imagePullSecrets | nindent 2 }}
{{- end }}
{{- end -}}

{{/*
Full image reference for a custom service.
Usage: include "clinical-diagnostic-assistant.image" (dict "root" . "svc" .Values.images.ner)
*/}}
{{- define "clinical-diagnostic-assistant.image" -}}
{{- $registry := .root.Values.images.registry -}}
{{- $repo := .svc.repository -}}
{{- $tag := tpl (.svc.tag | default "latest") .root -}}
{{- if $registry -}}
{{- printf "%s%s:%s" $registry $repo $tag -}}
{{- else -}}
{{- printf "%s:%s" $repo $tag -}}
{{- end -}}
{{- end -}}

{{/*
Orchestrator in-cluster URL.
*/}}
{{- define "clinical-diagnostic-assistant.orchestratorUrl" -}}
http://{{ include "clinical-diagnostic-assistant.fullname" . }}-orchestrator:{{ .Values.ports.orchestrator }}
{{- end -}}

{{/*
NER service in-cluster URL.
*/}}
{{- define "clinical-diagnostic-assistant.nerUrl" -}}
http://{{ include "clinical-diagnostic-assistant.fullname" . }}-ner:{{ .Values.ports.ner }}
{{- end -}}

{{/*
Embedding service in-cluster URL.
*/}}
{{- define "clinical-diagnostic-assistant.embeddingUrl" -}}
http://{{ include "clinical-diagnostic-assistant.fullname" . }}-embedding:{{ .Values.ports.embedding }}
{{- end -}}

{{/*
MedCAT service in-cluster URL.
*/}}
{{- define "clinical-diagnostic-assistant.medcatUrl" -}}
http://{{ include "clinical-diagnostic-assistant.fullname" . }}-medcat:{{ .Values.ports.medcat }}
{{- end -}}

{{/*
Neo4j in-cluster Bolt URL.
*/}}
{{- define "clinical-diagnostic-assistant.neo4jBoltUrl" -}}
bolt://{{ include "clinical-diagnostic-assistant.fullname" . }}-neo4j:{{ .Values.ports.neo4jBolt }}
{{- end -}}

{{/*
Neo4j in-cluster HTTP (browser) URL.
*/}}
{{- define "clinical-diagnostic-assistant.neo4jHttpUrl" -}}
http://{{ include "clinical-diagnostic-assistant.fullname" . }}-neo4j:{{ .Values.ports.neo4jHttp }}
{{- end -}}

{{/*
Langfuse web in-cluster URL.
*/}}
{{- define "clinical-diagnostic-assistant.langfuseWebUrl" -}}
http://{{ include "clinical-diagnostic-assistant.fullname" . }}-langfuse-web:{{ .Values.ports.langfuseWeb }}
{{- end -}}

{{/*
Validated deploymentProfile: "standard" (default) or "knowledge-graph".
*/}}
{{- define "clinical-diagnostic-assistant.deploymentProfile" -}}
{{- $profile := .Values.deploymentProfile | default "standard" -}}
{{- if not (has $profile (list "standard" "knowledge-graph")) -}}
{{- fail (printf "deploymentProfile must be \"standard\" or \"knowledge-graph\", got %q" $profile) -}}
{{- end -}}
{{- $profile -}}
{{- end -}}

{{/*
Effective medcat.enabled: explicit value wins, else derived from deploymentProfile.
*/}}
{{- define "clinical-diagnostic-assistant.medcatEnabled" -}}
{{- if kindIs "invalid" .Values.medcat.enabled -}}
{{- eq (include "clinical-diagnostic-assistant.deploymentProfile" .) "knowledge-graph" -}}
{{- else -}}
{{- .Values.medcat.enabled -}}
{{- end -}}
{{- end -}}

{{/*
Effective neo4j.enabled: explicit value wins, else derived from deploymentProfile.
*/}}
{{- define "clinical-diagnostic-assistant.neo4jEnabled" -}}
{{- if kindIs "invalid" .Values.neo4j.enabled -}}
{{- eq (include "clinical-diagnostic-assistant.deploymentProfile" .) "knowledge-graph" -}}
{{- else -}}
{{- .Values.neo4j.enabled -}}
{{- end -}}
{{- end -}}

{{/*
Effective orchestrator.graphEnabled: explicit value wins, else derived from deploymentProfile --
but never true when Neo4j itself isn't enabled. This chart has no external-Neo4j override (the
orchestrator only ever gets the in-cluster bolt URL), so graph queries can never actually
succeed without neo4j.enabled also resolving true -- letting graphEnabled resolve true anyway
would ship a GRAPH_ENABLED=true orchestrator with no Neo4j to query and no secret to read
credentials from.
*/}}
{{- define "clinical-diagnostic-assistant.graphEnabled" -}}
{{- if ne (include "clinical-diagnostic-assistant.neo4jEnabled" .) "true" -}}
false
{{- else if kindIs "invalid" .Values.orchestrator.graphEnabled -}}
{{- eq (include "clinical-diagnostic-assistant.deploymentProfile" .) "knowledge-graph" -}}
{{- else -}}
{{- .Values.orchestrator.graphEnabled -}}
{{- end -}}
{{- end -}}

{{/*
Langfuse project API keys as explicit secretKeyRef env entries -- least privilege: consumers
that only talk to the Langfuse API get these two keys, never the whole langfuse secret
(which also holds DB/ClickHouse/Redis/S3 credentials and the encryption key).
*/}}
{{- define "clinical-diagnostic-assistant.langfuseApiKeyEnv" -}}
- name: LANGFUSE_PUBLIC_KEY
  valueFrom:
    secretKeyRef:
      name: {{ .Values.secrets.langfuseSecret }}
      key: LANGFUSE_PUBLIC_KEY
- name: LANGFUSE_SECRET_KEY
  valueFrom:
    secretKeyRef:
      name: {{ .Values.secrets.langfuseSecret }}
      key: LANGFUSE_SECRET_KEY
{{- end -}}

{{/*
Langfuse event-upload S3 settings, shared by langfuse-web and langfuse-worker. The S3 store is
external, not part of this chart. Fails the render when the evaluation harness is enabled without
an endpoint.
*/}}
{{- define "clinical-diagnostic-assistant.langfuseS3Env" -}}
{{- $s3 := .Values.langfuse.s3 -}}
{{- $secret := $s3.secretName | default .Values.secrets.langfuseSecret -}}
- name: LANGFUSE_S3_EVENT_UPLOAD_BUCKET
  value: {{ required "langfuse.s3.bucket is required when evaluator.enabled is true" $s3.bucket | quote }}
- name: LANGFUSE_S3_EVENT_UPLOAD_REGION
  value: {{ $s3.region | default "auto" | quote }}
- name: LANGFUSE_S3_EVENT_UPLOAD_ENDPOINT
  value: {{ required "langfuse.s3.endpoint is required when evaluator.enabled is true -- Langfuse needs an S3-compatible object store (see docs/DEPLOYMENT.md, Langfuse object storage)" $s3.endpoint | quote }}
- name: LANGFUSE_S3_EVENT_UPLOAD_FORCE_PATH_STYLE
  value: {{ $s3.forcePathStyle | toString | quote }}
- name: LANGFUSE_S3_EVENT_UPLOAD_ACCESS_KEY_ID
  valueFrom:
    secretKeyRef:
      name: {{ $secret }}
      key: {{ $s3.accessKeyIdKey | default "S3_ACCESS_KEY" }}
- name: LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY
  valueFrom:
    secretKeyRef:
      name: {{ $secret }}
      key: {{ $s3.secretAccessKeyKey | default "S3_SECRET_KEY" }}
{{- end -}}

{{/*
Langfuse hardening env shared by langfuse-web and langfuse-worker: anonymous usage telemetry
off by default (this blueprint handles clinical text), and -- web only, harmless on the worker --
self-service sign-up off, so only the headless-initialised admin user can log in.
*/}}
{{- define "clinical-diagnostic-assistant.langfuseHardeningEnv" -}}
- name: TELEMETRY_ENABLED
  value: {{ .Values.langfuse.telemetryEnabled | toString | quote }}
- name: AUTH_DISABLE_SIGNUP
  value: {{ .Values.langfuse.disableSignup | toString | quote }}
{{- end -}}

{{/*
"true" when an accessModes list allows several nodes to mount the volume read-write
(ReadWriteMany). With ReadWriteOnce a volume attaches to one node at a time, so pods that
share it must run on the same node and single-replica Deployments must roll out with
Recreate. Call with the accessModes list; an empty list means the ReadWriteOnce default.
*/}}
{{- define "clinical-diagnostic-assistant.multiNodeAccess" -}}
{{- if has "ReadWriteMany" (. | default list) -}}true{{- else -}}false{{- end -}}
{{- end -}}
