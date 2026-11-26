<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# PDF to Podcast

An end-to-end solution for converting PDF documents into podcast-style audio content. It leverages an agentic orchestration architecture with microservices for PDF processing, LLM-powered content generation, and text-to-speech synthesis.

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
