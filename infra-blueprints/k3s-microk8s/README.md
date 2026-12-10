<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# K3s / MicroK8s

Builds a K3s or MicroK8s cluster with the AMD GPU stack, `mlstorage` storage, and the AIM Engine, ready for Solution Blueprints.

## Documentation

- [Overview and quick start](docs/README.md)
- [Deployment guide](docs/DEPLOYMENT.md): deployment options, connecting, deploying models and Solution Blueprints, configuration reference
- [Full integration and validation guide](docs/K3S_MICROK8S_INTEGRATION_AND_VALIDATION_GUIDE.md)

## Structure

- `site.yml`: entry point, runs steps 1-9
- `playbooks/`: install, uninstall, and validation steps
- `vars/`: `versions.yml` (component versions), `configuration.yml` (settings), `secrets.yml.example` (credentials)
- `scripts/`: `deploy.sh`, `destroy.sh`, `validate-stack.sh`, and related helpers
- `templates/`: GPU Operator DeviceConfig and validation report templates
- `examples/`: AIM Engine and KServe model deployment manifests
- `docs/`: canonical user documentation

## Development

For infra blueprint guidance, see the [Infra Blueprints overview](../README.md).
