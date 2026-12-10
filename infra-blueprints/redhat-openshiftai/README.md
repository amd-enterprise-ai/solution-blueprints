<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Red Hat OpenShift AI

Installs the AMD GPU stack and Red Hat OpenShift AI on an existing OpenShift cluster with AMD Instinct GPUs, ready to serve AMD AIM models and to run AMD Solution Blueprints.

## Documentation

- [Overview and quick start](docs/README.md)
- [Deployment guide](docs/DEPLOYMENT.md): deployment options, deploying and testing models, validation, clean up

## Structure

- `site.yml`: entry point, runs steps 1-5
- `playbooks/`: install, uninstall, and validation steps
- `vars/`: `versions.yml` (operator channels and driver version), `configuration.yml` (settings), `secrets.yml.example` (credentials)
- `scripts/`: `deploy.sh`, `destroy.sh`, `deploy-models.sh`, `validate-stack.sh`
- `cluster-config/`: operator, OpenShift AI, and storage manifests applied by the playbooks
- `templates/`: GPU Operator DeviceConfig and validation report templates
- `examples/`: AMD AIM model deployment manifests (ServingRuntime and InferenceService)
- `docs/`: user documentation and architecture diagrams

## Development

For infra blueprint guidance, see the [Infra Blueprints overview](../README.md).
