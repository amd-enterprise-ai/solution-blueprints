<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Solution Blueprints

This directory contains the Kubernetes and Helm based AMD Solution Blueprints.

The canonical human-facing documentation for a blueprint lives under that blueprint's `docs/` directory:

- `docs/README.md`: Overview, architecture, features, and quick start
- `docs/DEPLOYMENT.md`: Advanced deployment and configuration details

Each blueprint's root `README.md` is a short chart index with links to `docs/README.md` and `docs/DEPLOYMENT.md` and the chart layout.

## Structure

- `<blueprint>/Chart.yaml`: Chart metadata and annotations
- `<blueprint>/values.yaml`: Default configuration
- `<blueprint>/templates/`: Rendered Kubernetes resources
- `<blueprint>/docs/`: Canonical blueprint documentation

## Local Development

Local development is blueprint-specific; some blueprints require additional steps such as building container images or supplying external services. Read the blueprint’s `docs/README.md` and `docs/DEPLOYMENT.md` before deploying.

The general workflow, from a blueprint directory, is:

```bash
helm dependency build
name="my-deployment"
namespace="my-namespace"
helm template $name . \
  | kubectl apply -f - -n $namespace
```
