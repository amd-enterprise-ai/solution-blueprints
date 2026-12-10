# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Build-time guard: assert the RESOLVED versions of the load-bearing packages.

Used by services/agent/Dockerfile, which builds from the blueprint root and so
can COPY this file.

WHY THIS EXISTS
    services/agent/Dockerfile strips the ``torch==`` / ``torchvision`` pins out
    of REINVENT4's pyproject before running ``install.py``, and torch comes from
    the digest-pinned base image. The REINVENT4 dependency set is held by
    services/agent/constraints.txt.
    A base-image re-bump or a change to the constraints can still swap
    torch, numpy, scipy or rdkit underneath us and still produce an image that
    imports cleanly, but misbehaves at run time.

    This script turns that silent drift into a readable build failure.

HOW TO BUMP
    The expected values are Dockerfile ``ARG``s near the top of the Dockerfile
    (EXPECTED_TORCH, EXPECTED_NUMPY, EXPECTED_SCIPY, EXPECTED_RDKIT). When a
    base-image or upstream bump is intentional, build once, read the actual
    versions from this script's failure message, and update the ARGs (and
    services/agent/requirements-repair.txt for the agent's numpy/scipy/rdkit) to
    match. Never relax the check instead.

MATCHING
    Prefix match on the distribution version, so local build suffixes are
    tolerated (the ROCm wheels report e.g. ``2.8.0+rocm7.0``). Give the ARG the
    full version you expect; a longer expected value simply matches more
    strictly. An unset ARG is a build failure, not a silent skip.
"""

from __future__ import annotations

import os
import sys
from importlib.metadata import PackageNotFoundError, version

DISTS = ("torch", "numpy", "scipy", "rdkit")
EXPECTED = {dist: os.environ.get(f"EXPECTED_{dist.upper()}", "") for dist in DISTS}

problems: list[str] = []
report: list[str] = []

for dist, expected in EXPECTED.items():
    if not expected:
        problems.append(f"{dist}: no expected version given (EXPECTED_{dist.upper()} is unset/empty)")
        continue
    try:
        actual = version(dist)
    except PackageNotFoundError:
        problems.append(f"{dist}: not installed, expected {expected}")
        continue
    report.append(f"{dist}=={actual}")
    if not actual.startswith(expected):
        problems.append(f"{dist}: resolved {actual}, expected {expected}*")

if problems:
    print("BUILD-TIME VERSION DRIFT — the resolved dependency set is not the expected one:", file=sys.stderr)
    for p in problems:
        print(f"  - {p}", file=sys.stderr)
    print(
        "Either the base image or an upstream resolution changed. If the change is\n"
        "intended, update the EXPECTED_* ARGs in this service's Dockerfile (and\n"
        "services/agent/requirements-repair.txt for the agent's numpy/scipy/rdkit) to the\n"
        "versions above, then rebuild. Do not remove this check.",
        file=sys.stderr,
    )
    sys.exit(1)

print("version check OK: " + ", ".join(report))
