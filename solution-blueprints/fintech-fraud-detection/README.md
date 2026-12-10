<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# FinTech Fraud Detection

Real-time financial transaction fraud detection system deployed on AMD Instinct GPUs in Kubernetes. Each transaction is scored through a three-stage pipeline: a configurable rules engine applies deterministic fraud rules, a three-layer GraphSAGE Graph Neural Network extracts relational features from a transaction graph built on shared card and identity keys, and an XGBoost classifier combines tabular features with GNN embeddings to produce a final fraud probability. Both ML models are served from a single AMD GPU by one BentoML service, with a CPU fallback. A FastAPI backend orchestrates scoring and a React streaming frontend replays the IEEE-CIS dataset at configurable speed, displaying live fraud decisions, rule matches, escalations, and financial impact metrics.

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
