<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# AIM Deployment Options

AIMs can be deployed in multiple ways depending on the use case and infrastructure:

## AIM-Engine

AIM Engine is a Kubernetes operator that simplifies the deployment and management of AI inference workloads on AMD accelerators. It provides a declarative, cloud-native approach to running ML models at scale. AIM Engine automatically resolves the AIM model, selects an optimal runtime configuration for your hardware, deploys a KServe InferenceService, and optionally creates HTTP routing through Gateway API. In addition to standard KServe deployment, AIM-Engine offers:

- Automatic discovery of AIMs catalog and images
- Automatic selection of optimized images and profiles to match discovered accelerators
- Automatic model lifecycle management of model caches
- Automatic resource requests/allocation by model type
- Simple, single CRD to handle everything from routing to auto-scaling

## Raw Kubernetes Deployment

AIMs can be deployed with Kubernetes without additional dependencies. Raw Kubernetes deployment may serve basic requirements where aforementioned features of AIM-Engine are unnecessary. Kubernetes requires specifying an image and parameters that the image may require. AIM supports many models but their deployment process is fairly similar.

## KServe

KServe is a Kubernetes-based platform for model serving that provides standardized APIs and advanced features like autoscaling, canary deployments, and multi-framework support. It simplifies the deployment and management of machine learning models at scale. AIM can be integrated with KServe to provide optimized inference services for large AI models on AMD accelerators.

## Docker

AIMs can be run with Docker for development and low-scale use cases, following standard Docker workflows with AIM-specific environment variable configuration.
