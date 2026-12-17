#!/usr/bin/env python3

# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT
"""Export OmDet-Turbo to the ONNX model the pipeline's detector servers load.

OmDet-Turbo is an open-vocabulary detector: it finds whatever its text prompts name. The
pipeline always looks for the same classes, so the prompts are encoded once here and folded
into the graph as constants, leaving a model whose only input is a batch of uint8 RGB frames.
Input normalisation is in the graph as well, so it runs on the GPU.

The traced graph is specific to its batch size, and MIGraphX compiles for a fixed shape in any
case, so the batch size is set here and becomes part of the model's input shape. The class
names are stored in the model's metadata, where the detector server reads them.

Usage::

    python scripts/export_omdet_onnx.py --output smart_city/models/omdet-turbo-swin-tiny.onnx
"""
from __future__ import annotations

import argparse
import warnings
from pathlib import Path

import numpy as np
import onnx
import torch
from transformers import AutoProcessor, OmDetTurboForObjectDetection

MODEL_ID = "omlab/omdet-turbo-swin-tiny-hf"
# Pinned so that rebuilding the image exports the same weights.
MODEL_REVISION = "7fe93cecfb770c4d76cf71163956221249cab566"


class FixedVocabularyDetector(torch.nn.Module):
    """OmDet-Turbo with its prompts and input normalisation built in."""

    def __init__(
        self,
        model: OmDetTurboForObjectDetection,
        processor: AutoProcessor,
        labels: list[str],
        batch: int,
    ) -> None:
        super().__init__()
        self.model = model
        ip = processor.image_processor
        # The processor only tokenises text together with an image, so a blank frame stands
        # in for one and its pixels are discarded.
        blank = np.zeros((ip.size["height"], ip.size["width"], 3), dtype=np.uint8)
        enc = processor(images=[blank], text=[labels], return_tensors="pt")
        self.prompts = {
            "tasks_input_ids": enc["tasks_input_ids"].repeat(batch, 1),
            "tasks_attention_mask": enc["tasks_attention_mask"].repeat(batch, 1),
            "classes_input_ids": enc["classes_input_ids"].repeat(batch, 1),
            "classes_attention_mask": enc["classes_attention_mask"].repeat(batch, 1),
            "classes_structure": torch.full((batch,), len(labels), dtype=torch.long),
        }
        scale = ip.rescale_factor if ip.do_rescale else 1.0
        mean = ip.image_mean if ip.do_normalize else [0.0, 0.0, 0.0]
        std = ip.image_std if ip.do_normalize else [1.0, 1.0, 1.0]
        self.register_buffer("scale", torch.tensor(scale, dtype=torch.float32))
        self.register_buffer("mean", torch.tensor(mean, dtype=torch.float32).view(1, 3, 1, 1))
        self.register_buffer("std", torch.tensor(std, dtype=torch.float32).view(1, 3, 1, 1))

    def forward(self, images: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        pixel_values = (images.float() * self.scale - self.mean) / self.std
        out = self.model(pixel_values=pixel_values, **self.prompts)
        return out.decoder_coord_logits, out.decoder_class_logits


def export(model_id: str, revision: str, labels: list[str], batch: int, opset: int, output: Path) -> None:
    """Export the fixed-vocabulary detector to ONNX at output."""
    print(f"Loading {model_id} at revision {revision} ...")
    processor = AutoProcessor.from_pretrained(model_id, revision=revision)
    model = OmDetTurboForObjectDetection.from_pretrained(model_id, revision=revision).eval()
    detector = FixedVocabularyDetector(model, processor, labels, batch).eval()

    size = processor.image_processor.size
    sample = torch.full((batch, 3, size["height"], size["width"]), 128, dtype=torch.uint8)
    output.parent.mkdir(parents=True, exist_ok=True)
    print(f"Exporting {labels} at batch {batch}, {size['width']}x{size['height']}, opset {opset} ...")
    with torch.no_grad(), warnings.catch_warnings():
        # OmDet-Turbo caches prompt embeddings by token ids. Running it once first means the
        # trace finds them cached and records them as constants, so the exported model
        # neither carries the text encoder nor runs it on every batch.
        detector(sample)
        # Tracing turns the prompt handling's Python-side values into constants and warns
        # about each one; that is the intent here.
        warnings.simplefilter("ignore")
        torch.onnx.export(
            detector,
            (sample,),
            str(output),
            opset_version=opset,
            dynamo=False,
            input_names=["images"],
            output_names=["boxes", "class_logits"],
        )

    graph = onnx.load(str(output))
    if any("language_backbone" in t.name for t in graph.graph.initializer):
        raise RuntimeError(
            "The text encoder was traced into the model, so it would re-encode the prompts on "
            "every batch. The installed transformers does not cache prompt embeddings the way "
            "this export relies on."
        )
    for key, value in {"labels": ",".join(labels), "source": f"{model_id}@{revision}"}.items():
        entry = graph.metadata_props.add()
        entry.key, entry.value = key, value
    onnx.checker.check_model(graph)
    onnx.save(graph, str(output))
    size_mb = output.stat().st_size / (1024 * 1024)
    print(f"Done. {output} ({size_mb:.1f} MB, {len(graph.graph.node)} nodes)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Export OmDet-Turbo with a fixed vocabulary to ONNX")
    parser.add_argument("--model", default=MODEL_ID, help=f"Hugging Face model id (default: {MODEL_ID})")
    parser.add_argument("--revision", default=MODEL_REVISION, help="Model revision to export")
    parser.add_argument(
        "--labels",
        default="person,car",
        help="Comma-separated classes to detect; each must be in combined_pipeline/inference/vocabulary.py",
    )
    parser.add_argument("--batch", type=int, default=16, help="Frames per inference, fixed in the model")
    parser.add_argument("--opset", type=int, default=17, help="ONNX opset; GridSample needs 16 or later")
    parser.add_argument(
        "--output",
        default="smart_city/models/omdet-turbo-swin-tiny.onnx",
        help="Output .onnx path (default: smart_city/models/omdet-turbo-swin-tiny.onnx)",
    )
    args = parser.parse_args()

    labels = [label.strip() for label in args.labels.split(",") if label.strip()]
    export(args.model, args.revision, labels, args.batch, args.opset, Path(args.output))


if __name__ == "__main__":
    main()
