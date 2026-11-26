<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Protein Structure Prediction

A self-hosted web interface for OpenFold3 biomolecular structure prediction on AMD GPUs. Users submit protein, RNA, DNA, and ligand chains, choose an MSA option, and view the predicted structure in a 3D viewer. Inference runs on the published OpenFold3 AIM image.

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
