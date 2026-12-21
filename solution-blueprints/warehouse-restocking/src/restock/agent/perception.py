# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Vision checks with a vision-language model (VLM) on rendered camera images.

- Box QA: a top-down photo of every box before it ships; the VLM counts the fruit by type and the count is
  compared with what the robots packed.
- Spill check: a photo of every robot station; the VLM looks for fruit outside the crates and boxes.
- Crate check: a photo of a crate with a number on every fruit; the VLM lists the bruised ones and the robots
  leave them in the crate (`World.rejected`). It runs before the robots pick from a crate, and for every crate
  in a shelf audit.

Each result also holds the simulator's ground truth, so the UI shows where the model was right. The robots
still grasp with ground-truth positions: a VLM does not give millimetre-accurate poses.
"""

from __future__ import annotations

import asyncio
import collections
import concurrent.futures
import functools
import itertools
import logging
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from restock.agent.llm import LLMClient, LLMError, image_part, parse_json
from restock.grasping.geometry import is_covered
from restock.sim.camera import Cameras, to_jpeg

log = logging.getLogger("restock.perception")

LOOKS = {
    "apple": "red with yellow streaks or patches, round, with a short stem",
    "orange": "bright orange and round, with a small green spot at the stem end",
    "kiwi": "small, brown and oval, easy to miss on the brown cardboard",
    "pear": (
        "yellow-green and pear-shaped: a round body that narrows into a neck with a stem. One pear is ONE piece, "
        "also when it lies on its side and the body and neck look like two overlapping circles"
    ),
}
MAX_IMAGES = 60


def _number(value: Any) -> int | None:
    """A non-negative count from a model answer (12, "12", 12.0), else None."""
    try:
        n = round(float(value))
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def _numbers(value: Any, n: int) -> list[int]:
    """Mark numbers from a model answer ([3, "7", "#12"]), within 1..n, without duplicates."""
    out: list[int] = []
    for v in value if isinstance(value, list) else []:
        num = _number(str(v).strip().lstrip("#"))
        if num is not None and 1 <= num <= n and num not in out:
            out.append(num)
    return out


def mark_fruit(img: np.ndarray, pixels: np.ndarray, margin: int = 12) -> tuple[Image.Image, list[int]]:
    """Draw 1, 2, ... on the fruit inside the image, in reading order (rows top to bottom, then left to right).
    Returns the image and, for every mark, the index of its point in `pixels`."""
    h, w = img.shape[:2]
    inside = [i for i, (u, v) in enumerate(pixels) if margin < u < w - margin and margin < v < h - margin]
    row = max(1.0, h / 14)
    order = sorted(inside, key=lambda i: (round(pixels[i][1] / row), pixels[i][0]))
    im = Image.fromarray(img)
    draw = ImageDraw.Draw(im)
    font = ImageFont.load_default(size=max(12, h // 36))
    for k, i in enumerate(order, 1):
        u, v = pixels[i]
        draw.text((u, v), str(k), fill="white", stroke_width=2, stroke_fill="black", anchor="mm", font=font)
    return im, order


def _looks(items) -> str:
    return "; ".join(f"{t}: {LOOKS.get(t, t)}" for t in items)


def _item_name(name: Any, items) -> str | None:
    """Map a model's fruit name ("Kiwis", " apple ") to a product name, or None."""
    s = str(name or "").strip().lower()
    for cand in (s, s[:-1], s[:-2]):  # kiwis, oranges -> kiwi, orange; peaches -> peach
        if cand in items:
            return cand
    return None


def _count_pieces(pieces: Any, items) -> dict[str, int]:
    """Count a per-piece list ([{"type": "kiwi", ...}, ...]) by product.

    Models count more reliably when they list every piece than when they answer with totals directly.
    """
    out: dict[str, int] = {}
    for p in pieces if isinstance(pieces, list) else []:
        t = _item_name(p.get("type") if isinstance(p, dict) else p, items)
        if t:
            out[t] = out.get(t, 0) + 1
    return out


class Perception:
    def __init__(self, srv, llm: LLMClient, cameras: Cameras):
        self.srv, self.rt, self.llm, self.cameras = srv, srv.rt, llm, cameras
        self.cfg = srv.rt.cfg.perception
        self.size = tuple(self.cfg.image_size)
        self.items = list(srv.rt.world.items)
        self.results: collections.deque[dict] = collections.deque(maxlen=100)
        self.box_qa: dict[str, dict] = {}  # request_id -> latest box QA result
        self.images: collections.OrderedDict[str, bytes] = collections.OrderedDict()
        self._ids = itertools.count(1)
        self._lock = asyncio.Lock()  # one VLM check at a time keeps a small model responsive

    @property
    def enabled(self) -> bool:
        return self.llm.configured

    def _store(self, kind: str, jpeg: bytes) -> str:
        image_id = f"{kind}-{next(self._ids)}"
        self.images[image_id] = jpeg
        while len(self.images) > MAX_IMAGES:
            self.images.popitem(last=False)
        return image_id

    def _publish(self, result: dict) -> dict:
        self.results.append(result)
        self.srv.hub.publish({**result, "event": True})
        return result

    async def _sim(self, fn):
        return await asyncio.wrap_future(self.srv.call_in_sim(fn))

    async def _ask(self, prompt: str, jpeg: bytes, max_tokens: int = 300) -> dict:
        messages = [{"role": "user", "content": [{"type": "text", "text": prompt}, image_part(jpeg)]}]
        async with self._lock:
            text = await self.llm.chat(messages, max_tokens=max_tokens, temperature=0.0)
        obj = parse_json(text)
        if not isinstance(obj, dict):
            raise LLMError(f"the vision model did not answer with JSON: {text[:200]!r}")
        return obj

    # ---------------- box QA (the last station holds every packed box for it, see StationWorker)
    def check_box(self, box, request_id: str, packed: dict[str, int]) -> concurrent.futures.Future:
        """Simulation thread: snapshot the scene with the packed box at the last station; render it and ask the VLM.
        The future is done when the result is published (also when the check fails)."""
        loop = self.srv.hub.loop
        if loop is None or not self.enabled:
            done: concurrent.futures.Future = concurrent.futures.Future()
            done.set_result(None)
            return done
        w = self.rt.world
        truth: dict[str, int] = {}
        for n in w.box_contents(box):
            truth[w.item_type[n]] = truth.get(w.item_type[n], 0) + 1
        snap, size, sim_time = self.cameras.snapshot(), self.size, round(w.time, 3)
        photo = self.cameras.submit(lambda c: to_jpeg(c.box_view(box, size, snap)))
        return asyncio.run_coroutine_threadsafe(self._box_qa(request_id, photo, dict(packed), truth, sim_time), loop)

    async def _box_qa(self, request_id, photo, expected, truth, sim_time) -> None:
        try:
            jpeg = await asyncio.wrap_future(photo)
            await self.inspect_box(request_id, jpeg, expected, truth, sim_time)
        except Exception:
            log.exception("box QA of %s failed", request_id)

    async def inspect_box(self, request_id: str, jpeg: bytes, expected: dict, truth: dict, sim_time=None) -> dict:
        prompt = (
            "This is a top-down photo of an open cardboard box on a conveyor belt in a warehouse. "
            f"Fruit types: {_looks(self.items)}. Go through the box row by row and list every piece of fruit "
            "inside it, one entry per piece; count each fruit once, by its body. Ignore anything outside the box. "
            "Answer with JSON only, for example "
            '{"pieces": [{"type": "apple", "where": "top left"}, {"type": "kiwi", "where": "centre"}], '
            '"notes": "short remark"}.'
        )
        res: dict[str, Any] = {
            "type": "box_inspected",
            "request_id": request_id,
            "expected": expected,
            "truth": truth,
            "image_id": self._store("box", jpeg),
            "sim_time": sim_time,
        }
        try:
            obj = await self._ask(prompt, jpeg, max_tokens=600)
            observed = _count_pieces(obj.get("pieces"), self.items)
            res.update(observed=observed, notes=str(obj.get("notes", ""))[:200])
            res["verdict"] = "pass" if observed == expected else "mismatch"
            res["model_correct"] = observed == truth
        except LLMError as e:
            res.update(verdict="error", error=str(e))
        self.box_qa[request_id] = res
        while len(self.box_qa) > 500:
            self.box_qa.pop(next(iter(self.box_qa)))
        return self._publish(res)

    # ---------------- crate check (before picking)
    def check_crate(self, typ: str) -> concurrent.futures.Future:
        """Simulation thread (a Pick skill): photograph the crate of `typ` with a number on every fruit on top,
        ask the VLM which are bruised. The future resolves to the names of the fruit it calls bruised."""
        loop = self.srv.hub.loop
        if loop is None or not self.enabled:
            done: concurrent.futures.Future = concurrent.futures.Future()
            done.set_result(set())
            return done
        names, points, truth = self._crate_state(self.rt.world, typ)
        snap, size, sim_time = self.cameras.snapshot(), self.size, round(self.rt.world.time, 3)
        photo = self.cameras.submit(lambda c: c.crate_view_points(typ, size, snap, points))
        return asyncio.run_coroutine_threadsafe(self._flagged(typ, names, truth, photo, sim_time), loop)

    @staticmethod
    def _crate_state(w, typ: str) -> tuple[list[str], np.ndarray, dict[str, bool]]:
        """Simulation thread: the fruit on top in the crate of `typ`, their positions, and the bruised ones (name ->
        True if a patch faces the camera; a fruit that rolled can hide its patches)."""
        names = [n for n in w.items_in_tray(typ) if not is_covered(w, n)]
        points = np.array([w.item_pos(n) for n in names]).reshape(-1, 3)
        return names, points, {n: w.bruise_visible(n) for n in names if n in w.bruised}

    async def _flagged(self, typ: str, names: list[str], truth: dict[str, bool], photo, sim_time) -> set[str]:
        return (await self._crate_check(typ, names, truth, photo, sim_time))[0]

    async def _crate_check(
        self, typ: str, names: list[str], truth: dict[str, bool], photo, sim_time
    ) -> tuple[set[str], dict[str, Any]]:
        """Ask the VLM which numbered fruit are bruised; publish the result. Returns (flagged names, result)."""
        shot = await asyncio.wrap_future(photo)
        if shot is None or not names:
            return set(), {"type": "crate_check", "item": typ, "shown": 0, "flagged": 0, "sim_time": sim_time}
        img, pixels = shot
        marked, order = mark_fruit(img, pixels)
        shown = [names[i] for i in order]
        jpeg = to_jpeg(np.asarray(marked))
        prompt = (
            f"This is a top-down photo of a crate of {typ}s ({LOOKS.get(typ, typ)}). Each fruit is marked with a "
            "white number. Some fruit are bruised: they have one or more distinct dark brown or black patches on "
            "the skin, clearly darker than the rest of the fruit. These are NOT bruises: the natural colour "
            "variation of the skin (yellow, green or red areas, streaks, small light dots), the stem, a leaf, the "
            "small spot at the stem end, the number drawn on the fruit, and the darker shading toward the fruit's "
            "edge. Check each number, and list only the fruit with a clear dark patch; an empty list if there are "
            'none. Answer with JSON only: {"bruised": [<numbers>]}'
        )
        # scored only on what the camera can see: a bruise turned away is neither found nor missed, and flagging it
        # is not wrong either
        bruised = set(truth) & set(shown)
        visible = {n for n in bruised if truth[n]}
        res: dict[str, Any] = {
            "type": "crate_check",
            "item": typ,
            "image_id": self._store("crate", jpeg),
            "shown": len(shown),
            "truth_bruised": len(visible),
            "hidden_bruised": len(bruised - visible),
            "sim_time": sim_time,
        }
        flagged: set[str] = set()
        try:
            obj = await self._ask(prompt, jpeg, max_tokens=200)
            flagged = {shown[k - 1] for k in _numbers(obj.get("bruised"), len(shown))}
            res.update(
                flagged=len(flagged),
                found=len(flagged & visible),
                false_flags=len(flagged - bruised),
                missed=len(visible - flagged),
            )
        except LLMError as e:
            res["error"] = str(e)
        log.info("crate check %s: %s", typ, {k: v for k, v in res.items() if k not in ("type", "image_id")})
        self._publish(res)
        return flagged, res

    # ---------------- shelf audit: the crate check on every crate
    async def audit_shelves(self) -> dict:
        """Look for bruised fruit in every crate and set it aside (it stays in the crate, not sold, until a refill
        takes it away). One crate check result per crate is published."""

        def state(rt):
            w = rt.world
            crates = [(t, *self._crate_state(w, t)) for t in self.items if w.crate_of(t) is not None]
            return self.cameras.snapshot(), crates, round(w.time, 3)

        snap, crates, sim_time = await self._sim(state)
        results = []
        for typ, names, points, truth in crates:
            photo = self.cameras.submit(
                functools.partial(Cameras.crate_view_points, item=typ, size=self.size, data=snap, points=points)
            )
            flagged, res = await self._crate_check(typ, names, truth, photo, sim_time)

            def set_aside(rt, t=typ, f=flagged):
                w = rt.world
                w.rejected |= f & set(w.items_in_tray(t))
                w.crate_checked[t] = w.time

            await self._sim(set_aside)
            results.append(res)
        summary = ", ".join(
            f"{r['item']}: {r['flagged']} set aside" if "flagged" in r else f"{r['item']}: {r.get('error', 'no check')}"
            for r in results
        )
        return {"type": "shelf_audit", "crates": results, "summary": summary, "sim_time": sim_time}

    # ---------------- spill check
    async def check_spills(self) -> dict:
        def state(rt):
            w = rt.world
            ys = [s.y for s in w.stations]
            near = [0] * len(ys)
            for n in w.stray_items():
                near[min(range(len(ys)), key=lambda k: abs(w.item_pos(n)[1] - ys[k]))] += 1
            return self.cameras.snapshot(), [(s.name, near[i]) for i, s in enumerate(w.stations)], w.time

        snap, rows, sim_time = await self._sim(state)

        def shoot(c: Cameras):
            return [(name, to_jpeg(c.station_view(i, self.size, snap)), truth) for i, (name, truth) in enumerate(rows)]

        shots = await asyncio.wrap_future(self.cameras.submit(shoot))

        async def one(station, jpeg, truth):
            prompt = (
                "This is a photo of a robot work cell in a warehouse: a robot arm, crates of fruit on tables, and a "
                "conveyor belt with cardboard boxes. Is any piece of fruit lying OUTSIDE the crates and boxes, for "
                "example on a table, on the conveyor belt or on the floor? Answer with JSON only, for example "
                '{"spilled": false, "count": 0, "where": "short description"}.'
            )
            row: dict[str, Any] = {"station": station, "truth_count": truth, "image_id": self._store("station", jpeg)}
            try:
                obj = await self._ask(prompt, jpeg)
                spilled = obj.get("spilled")
                if isinstance(spilled, str) and spilled.strip().lower() in ("true", "false"):
                    spilled = spilled.strip().lower() == "true"
                if not isinstance(spilled, bool):
                    raise LLMError(f"the vision model did not say whether fruit is spilled: {obj!r:.200}")
                row.update(spilled=spilled, count=obj.get("count"), where=str(obj.get("where", ""))[:200])
                row["agrees"] = spilled == (truth > 0)
            except LLMError as e:
                row.update(spilled=None, error=str(e), agrees=None)
            return row

        stations = [await one(*s) for s in shots]
        found = [s["station"] for s in stations if s.get("spilled")]
        summary = f"spilled fruit seen at {', '.join(found)}" if found else "no spilled fruit seen"
        return self._publish(
            {"type": "spill_check", "stations": stations, "summary": summary, "sim_time": round(sim_time, 3)}
        )

    async def run_periodic(self) -> None:
        """Spill checks every `spill_check_interval_s` seconds (wall clock), if configured."""
        interval = self.cfg.spill_check_interval_s
        if interval <= 0:
            return
        while not self.srv.stop.is_set():
            await asyncio.sleep(interval)
            if self.enabled:
                try:
                    await self.check_spills()
                except Exception:
                    log.exception("periodic spill check failed")
