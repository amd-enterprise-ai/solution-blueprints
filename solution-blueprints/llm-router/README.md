<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# LLM Router

Intelligent LLM routing system that automatically classifies prompts and routes them to optimal models based on task type or complexity. It has flexible support for adding custom endpoints and routing rules.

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
