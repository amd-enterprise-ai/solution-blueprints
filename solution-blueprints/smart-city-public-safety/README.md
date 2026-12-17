<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Smart City Public Safety

An on-premises GenAI solution for real-time crowd intelligence and incident reporting. RTSP camera streams are processed on AMD GPUs (OmDet-Turbo person and vehicle detection and DM-Count crowd density through ROCm and MIGraphX), each zone is graded SAFE or CRITICAL against its configured threshold, and an Orchestrator with two AMD GAIA agents (an Investigator over TimescaleDB and an SOP Advisor over Milvus RAG) produces policy-grounded incident reports. The report-generation LLM is served by an AMD Inference Microservice (AIM) through the aimchart-llm subchart. Runs on AMD Instinct and AMD Radeon GPUs, deployed on Kubernetes with Helm.

## Documentation

- [Overview and quick start](docs/README.md)
- [Deployment and configuration](docs/DEPLOYMENT.md)

## Chart Structure

- `Chart.yaml`: chart metadata, dependencies, and annotations
- `values.yaml`: default configuration
- `templates/`: rendered Kubernetes resources
- `docs/`: canonical user documentation

## Development

For blueprint development guidance, see the [Solution Blueprints development guide](../README.md).
