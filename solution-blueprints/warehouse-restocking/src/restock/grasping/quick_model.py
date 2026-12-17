# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Per-fruit quick-grasp limits learned from planning.

Every computed grasp future is a labelled example: the free room of the grasp before it (`grasp_ease`,
mm) and whether the grasp worked. Every quick grasp (no future computed) is one too. Per fruit type the
model counts successes and attempts in 1 mm bins of free room; the quick-grasp limit is the smallest
room from which ALL examples at or above it give a success rate whose 95 % lower bound (Wilson) is at
least `target`. Until a type has enough examples the default limit (3 mm, measured on all fruit) is used.

The counts are seeded from a shipped file (still crates, all four fruit types) and keep growing while the
robot works: the more the planner runs, the better the quick grasps get. Shaking crates are not counted
(quick grasps are not used while a crate shakes).
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import numpy as np

SEED = Path(__file__).with_name("quick_grasp_seed.json")
LO, HI = -30, 30  # mm range of the bins (1 mm each); outside values are clipped into the end bins


def wilson_lower(k: int, n: int, z: float = 1.96) -> float:
    if n == 0:
        return 0.0
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    s = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return float((c - s) / d)


class QuickGraspModel:
    def __init__(self, target: float = 0.97, min_n: int = 30, default_mm: float = 3.0, seed: Path | None = SEED):
        self.target, self.min_n, self.default_mm = target, min_n, default_mm
        self.ok: dict[str, np.ndarray] = {}
        self.n: dict[str, np.ndarray] = {}
        self._lock = threading.Lock()
        self._cache: dict[str, float] = {}
        if seed is not None and Path(seed).exists():
            self.load(seed)

    def _arrays(self, typ: str):
        if typ not in self.n:
            self.n[typ] = np.zeros(HI - LO + 1, int)
            self.ok[typ] = np.zeros(HI - LO + 1, int)
        return self.n[typ], self.ok[typ]

    def update(self, typ: str, ease_m: float, ok: bool) -> None:
        """One labelled grasp: free room `ease_m` (m), and whether it worked."""
        i = int(np.clip(np.floor(ease_m * 1000.0), LO, HI)) - LO
        with self._lock:
            n, k = self._arrays(typ)
            n[i] += 1
            k[i] += int(bool(ok))
            self._cache.pop(typ, None)

    def limit_m(self, typ: str) -> float:
        """Smallest free room (m) for a quick grasp of `typ`."""
        if typ in self._cache:
            return self._cache[typ]
        with self._lock:
            n, k = self._arrays(typ)
            n_ge, k_ge = np.cumsum(n[::-1])[::-1], np.cumsum(k[::-1])[::-1]  # examples with room >= bin
        lim = None
        for i in range(len(n_ge)):
            if n_ge[i] >= self.min_n and wilson_lower(int(k_ge[i]), int(n_ge[i])) >= self.target:
                lim = (LO + i) / 1000.0
                break
        # never more permissive than the data allows, never stricter than the measured default
        out = min(lim, self.default_mm / 1000.0) if lim is not None else self.default_mm / 1000.0
        self._cache[typ] = out
        return out

    def summary(self) -> dict:
        return {t: {"examples": int(self.n[t].sum()), "success": round(float(self.ok[t].sum() / max(self.n[t].sum(), 1)), 3),
                    "limit_mm": round(self.limit_m(t) * 1000, 1)} for t in sorted(self.n)}  # fmt: skip

    def save(self, path) -> None:
        with self._lock:
            data = {
                "bins_mm": [LO, HI],
                "n": {t: v.tolist() for t, v in self.n.items()},
                "ok": {t: v.tolist() for t, v in self.ok.items()},
            }
        Path(path).write_text(json.dumps(data))

    def load(self, path) -> None:
        data = json.loads(Path(path).read_text())
        assert data["bins_mm"] == [LO, HI]
        for t in data["n"]:
            self.n[t] = np.array(data["n"][t], int)
            self.ok[t] = np.array(data["ok"][t], int)
        self._cache.clear()
