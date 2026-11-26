# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
CLI entrypoint -- runs the exact same code path a Langfuse webhook trigger
does, with no HTTP server required. Used in CI and for manual runs.

Usage:
    python -m app.cli --dataset ddx-benchmark --run-name manual-2026-08-18
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from .wiring import run_evaluation_from_config


async def _main(dataset: str, run_name: str, concurrency: int) -> int:
    summary = await run_evaluation_from_config(dataset_name=dataset, run_name=run_name, concurrency=concurrency)
    print(f"Run '{summary.run_name}': {summary.succeeded}/{summary.total_items} succeeded, {summary.failed} failed")
    if summary.dataset_run_url:
        print(f"View results: {summary.dataset_run_url}")
    return 1 if summary.failed > 0 else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True, help="Langfuse dataset name")
    parser.add_argument("--run-name", required=True, help="Name for this evaluation run")
    parser.add_argument("--concurrency", type=int, default=5)
    args = parser.parse_args()

    exit_code = asyncio.run(_main(args.dataset, args.run_name, args.concurrency))
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
