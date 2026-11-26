<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Clinical Diagnostic Assistant

End-to-end clinical NLP pipeline that processes SOAP notes through a 14-step pipeline to produce structured differential diagnoses. Combines GLiNER NER, SapBERT embeddings, MedCAT UMLS/SNOMED concept linking, and MedGemma 27B LLM reasoning.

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
