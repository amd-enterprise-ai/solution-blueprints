<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Video Intelligence

Search and summarize large archives of recorded video. A vision-language model captions video segments, BGE-M3 text and CLIP image embeddings power hybrid retrieval in a vector database (ChromaDB), and an LLM produces recursive summaries and grounded, timestamp-cited answers across the archive. Includes object detection and multi-object tracking with boxes and IDs burned onto a tracking-overlay video.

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
