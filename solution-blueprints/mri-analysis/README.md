<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# MRI Analysis

AI-powered MRI analysis tool with a React web interface and LLM reporting.

## Documentation

- [Overview and quick start](docs/README.md)
- [Deployment and configuration](docs/DEPLOYMENT.md)

## Chart Structure

- `Chart.yaml`: chart metadata, dependencies, and annotations
- `values.yaml`: default configuration
- `templates/`: rendered Kubernetes resources
- `docs/`: canonical user documentation
- `frontend/`: React UI (Vite + TypeScript), built into the application image
- `backend/`: FastAPI service that serves the built UI and runs the analysis
- `docker/build.yaml`: tells CI which images to build and publish

## Development

For blueprint development guidance, see the [Solution Blueprints development guide](../README.md).
