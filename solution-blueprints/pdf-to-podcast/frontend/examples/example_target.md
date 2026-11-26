<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# AMD Inference Microservices (AIMs): Overview

## What Are AIMs?

AIM stands for AMD Inference Microservice. AIMs provide standardized, portable inference microservices for serving AI models on AMD Instinct™ GPUs, AMD Radeon™ Pro GPUs, and EPYC™ CPUs. AIMs use ROCm under the hood and are distributed as Docker images, making them straightforward to deploy and manage in containerized environments.

AIMs abstract away the complexities involved in configuring and serving AI models. They automatically choose optimal runtime parameters based on the user's input, the target hardware, and the model specifications.

## API and Integration

AIM exposes an HTTP API for every model. Large language models (LLMs) use an OpenAI-compatible API, which makes them easy to integrate with existing applications and services. Models for other use cases — such as biomolecular structure prediction, medical image segmentation, and text-to-video generation expose task-specific APIs. The deployment guide for each AIM documents its endpoints and request/response formats.

## Key Features

**Broad model support.** AIMs cover community models, custom fine-tuned models, and popular foundation models. Beyond language models, the catalog spans life sciences and healthcare, generative media, and weather and earth sciences.

**Intelligent configuration via profiles.** Profiles are predefined configurations optimized for specific models and hardware combinations. Profile selection is automated — the system picks the best profile based on the user's input, hardware, and model. Users can bypass automatic selection and specify a profile directly with an environment variable. Custom profiles can be created to suit specific needs.

**Automatic engine selection.** AIM runs language models on vLLM. Models requiring their own runner use BentoML or vLLM-Omni. The profile determines the engine, and AIM starts it automatically. AIM abstracts the engine away so the deployment steps are identical for all engines.

**Model downloading and caching.** Models can be downloaded from Hugging Face or from another source provided by the model publisher. Downloaded models can be cached in various ways to speed up subsequent runs. Downloading gated models from Hugging Face is fully supported.

**Logging and integration.** Logging is available at the container level and can be consumed by orchestrating frameworks. The AIM Runtime CLI simplifies integration with frameworks such as Kubernetes. AIMs expose an OpenAI-compatible API for LLMs and a task-specific HTTP API for all other model families.

## Supported Hardware

AIMs are validated and optimized for:
- **AMD Instinct™ GPUs** — the primary target for large-scale enterprise AI workloads
- **AMD Radeon™ Pro GPUs** — suitable for smaller models and developer workflows
- **AMD EPYC™ CPUs** — for CPU-only inference without a GPU requirement

## Summary

AIMs offer a production-ready, vendor-consistent way to deploy AI inference on AMD hardware. By combining hardware-optimized profiles, automatic engine selection, and an OpenAI-compatible API surface, they reduce the operational burden of deploying and maintaining AI services at scale.
