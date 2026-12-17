<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Warehouse Restocking

A digital twin of a small fulfilment line: two simulated robot arms pick fruit from crates and pack orders into boxes on a conveyor. An AI agent served by an AMD Inference Microservice (AIM) turns plain-language requests into orders and manages stock, and a vision-language model inspects boxes before shipping, audits the shelves and spots spilled fruit. The browser UI shows the live scene, orders, stock and events.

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
