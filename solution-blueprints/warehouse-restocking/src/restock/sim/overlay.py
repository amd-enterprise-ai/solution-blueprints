# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Information panel and caption for the live stream: order progress, stock, box state and socket messages.

The overlay listens to the same events the socket clients get, plus the commands the
server receives, so the stream shows exactly what the orchestrator sees.
"""

from __future__ import annotations

import functools
import json
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT_DIRS = [Path("/usr/share/fonts/truetype/noto"), Path("/usr/share/fonts/truetype/dejavu")]
FONT_FILES = {
    "regular": ["NotoSans-Regular.ttf", "DejaVuSans.ttf"],
    "bold": ["NotoSans-Bold.ttf", "DejaVuSans-Bold.ttf"],
    "mono": ["NotoSansMono-Regular.ttf", "DejaVuSansMono.ttf"],
}

BG = (24, 27, 33)
CARD = (34, 38, 46)
FG = (230, 232, 236)
DIM = (185, 185, 185)  # AMD gray 500
ACCENT = (237, 28, 36)  # AMD red
OK = (80, 200, 120)
WARN = (242, 101, 34)  # AMD orange
ERR = (237, 28, 36)  # AMD red
ITEM_COLORS = {"apple": (205, 30, 30), "orange": (255, 140, 20), "kiwi": (150, 110, 60), "pear": (170, 200, 60)}

STAGE_TEXT = {
    "queued": "Waiting in queue",
    "started": "Order started",
    "box_called": "Calling an empty box",
    "box_arrived": "Box at the station",
    "item_packed": "Packing items",
    "dispatched": "Box dispatched",
    "completed": "Completed",
    "partial": "Partial",
    "rejected": "Rejected",
    "failed": "Failed",
}


@functools.lru_cache(maxsize=32)
def _font(kind: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for d in FONT_DIRS:
        for name in FONT_FILES[kind]:
            p = d / name
            if p.exists():
                return ImageFont.truetype(str(p), size)
    return ImageFont.load_default(size)


@dataclass
class OrderView:
    id: str
    items: dict[str, int]
    packed: dict[str, int] = field(default_factory=dict)
    shortage: dict[str, int] = field(default_factory=dict)
    stage: str = "queued"
    error: str | None = None
    t_accept: float = 0.0
    t_done: float | None = None


class OverlayState:
    """Collects events and commands; read by the renderer."""

    def __init__(self, item_names: list[str], log_len: int = 12, stations: list[str] | None = None):
        self.items = item_names
        self.stations = {s: "idle" for s in (stations or [])}
        self.orders: dict[str, OrderView] = {}
        self.order_seq: list[str] = []
        self.stock: dict[str, dict[str, int]] = {}
        self.box = "parked"
        self.log: deque[tuple[float, str, str, tuple]] = deque(maxlen=log_len)
        self.caption = "Waiting for orders on tcp://:5555"
        self.caption_color = DIM
        self.robot_text = ""
        self.now = 0.0

    # ---- inputs
    def on_command(self, msg: dict, t: float) -> None:
        self.log.append((t, "->", _short(msg), FG))

    def on_event(self, ev: dict) -> None:
        typ = ev.get("type", "")
        t = float(ev.get("sim_time", self.now))
        rid = ev.get("request_id")
        o = self.orders.get(rid) if rid else None
        color = DIM
        if typ in ("accepted", "rejected"):
            rid = str(ev["request_id"])  # every order event carries its request_id
            o = OrderView(rid, dict(ev["items"]), shortage=dict(ev.get("shortage", {})), t_accept=t)
            self.orders[rid] = o
            self.order_seq.append(rid)
            color = WARN if o.shortage else FG
            if typ == "rejected":
                o.stage, o.t_done = "rejected", t
                self.stock = ev.get("stock", self.stock)
                self.caption, self.caption_color = f"Order {rid} rejected: out of stock", ERR
                color = ERR
            elif o.shortage:
                self.caption, self.caption_color = f"Order {rid}: short {_fmt(o.shortage)} - ships partial", WARN
        elif typ == "started" and o:
            o.stage = "started"
            self.caption, self.caption_color = f"Order {rid}: started", FG
        elif typ == "box_called":
            self.box = "arriving"
            self.caption, self.caption_color = "Conveyor brings an empty box", FG
        elif typ == "box_arrived":
            self.box = "at station"
            if o and o.stage in ("started", "queued"):
                o.stage = "box_arrived"
            sname = ev.get("station")
            if sname:
                self.stations[sname] = f"packing {rid}" if rid else "box waiting"
                self.caption, self.caption_color = f"Box {rid or ''} stopped at {_station_label(sname)}", FG
            else:
                self.caption, self.caption_color = "Box stopped at the robot", FG
        elif typ == "box_released":
            sname = ev.get("station")
            if sname:
                self.stations[sname] = "idle"
        elif typ == "item_packed" and o:
            o.packed = dict(ev["packed"])
            o.stage = "item_packed"
            n, total = sum(o.packed.values()), sum(o.items.values())
            where = f" at {_station_label(ev['station'])}" if ev.get("station") else ""
            self.caption, self.caption_color = f"{rid}: {ev['item']} packed{where} ({n} of {total})", OK
            color = OK
        elif typ == "dispatched" and o:
            o.stage = "dispatched"
            self.box = "leaving"
            self.caption, self.caption_color = f"Order {rid}: box goes to shipping", FG
            color = FG
        elif typ == "box_exited":
            self.box = "parked"
        elif typ == "item_short" and o:
            o.shortage = dict(ev.get("shortage", o.shortage))
            self.caption, self.caption_color = f"{ev['item'].capitalize()} could not be packed", WARN
            color = WARN
        elif typ == "completed" and o:
            o.t_done = t
            o.shortage = dict(ev.get("shortage", {}))
            self.stock = ev.get("stock", self.stock)
            if ev.get("status") == "partial":
                o.stage = "partial"
                self.caption = f"Order {rid} delivered partially - missing {_fmt(o.shortage)}"
                self.caption_color = WARN
                color = WARN
            else:
                o.stage = "completed"
                self.caption, self.caption_color = f"Order {rid} delivered to the store", OK
                color = OK
        elif typ == "failed" and o:
            o.stage, o.error, o.t_done = "failed", ev.get("error"), t
            self.caption, self.caption_color = f"Order {rid} failed: {ev.get('error')}", ERR
            color = ERR
        elif typ == "stock_refilled":
            self.stock = ev.get("stock", self.stock)
            self.caption, self.caption_color = f"Supplier restocked the shelves: {_fmt(ev.get('moved', {}))}", WARN
            color = WARN
        elif typ in ("skill_retry", "item_lost"):
            color = WARN
            if typ == "item_lost":
                self.stock = ev.get("stock", self.stock)
        if typ not in ("box_called", "box_exited", "started", "box_arrived", "box_released", "item_packed"):
            self.log.append((t, "<-", _short(ev), color))

    def on_reply(self, msg: dict, t: float) -> None:
        if msg.get("type") == "status":
            return
        self.log.append((t, "<-", _short(msg), ERR if msg.get("type") == "error" else DIM))

    def current(self) -> OrderView | None:
        """The order whose box is on the belt and not finished (the most recently started one)."""
        for rid in reversed(self.order_seq):
            if self.orders[rid].stage not in ("queued", "completed", "partial", "rejected", "failed"):
                return self.orders[rid]
        return None


def _station_label(name: str) -> str:
    return name.replace("_", " ").capitalize()


def _fmt(counts: dict[str, int]) -> str:
    return ", ".join(f"{n} {k}{'s' if n != 1 else ''}" for k, n in counts.items()) or "-"


def _short(msg: dict) -> str:
    m = {
        k: v for k, v in msg.items() if k not in ("event", "sim_time", "stock", "box_id", "remaining", "queue_position")
    }
    return json.dumps(m, separators=(",", ":"))


class OverlayRenderer:
    def __init__(self, width: int = 560, height: int = 1080, title: str = "Warehouse restocking digital twin"):
        self.w, self.h, self.title = width, height, title
        self.f_title = _font("bold", 27)
        self.f_h = _font("bold", 19)
        self.f_b = _font("regular", 18)
        self.f_bb = _font("bold", 18)
        self.f_s = _font("regular", 15)
        self.f_m = _font("mono", 13)
        self.f_cap = _font("bold", 30)

    # ---- helpers
    def _fit(self, d: ImageDraw.ImageDraw, text: str, font, maxw: int) -> str:
        if d.textlength(text, font=font) <= maxw:
            return text
        while text and d.textlength(text + "...", font=font) > maxw:
            text = text[:-1]
        return text + "..."

    def _card(self, d, y, h, title):
        d.rounded_rectangle([16, y, self.w - 16, y + h], 10, fill=CARD)
        d.text((30, y + 10), title, font=self.f_h, fill=DIM)
        return y + 42

    def _dot(self, d, x, y, r, color, filled):
        if filled:
            d.ellipse([x - r, y - r, x + r, y + r], fill=color)
        else:
            d.ellipse([x - r, y - r, x + r, y + r], outline=color, width=2)

    # ---- panel
    def panel(self, st: OverlayState) -> Image.Image:
        img = Image.new("RGB", (self.w, self.h), BG)
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, self.w, 6], fill=ACCENT)
        d.text((22, 20), self.title, font=self.f_title, fill=FG)
        arms = f"{len(st.stations)} x UR5e + Robotiq 2F-85" if len(st.stations) > 1 else "UR5e + Robotiq 2F-85"
        d.text((22, 58), f"MuJoCo  |  {arms}  |  sim time {st.now:6.1f} s", font=self.f_s, fill=DIM)

        # current order
        y = 92
        cur = st.current()
        last_done = next(
            (
                st.orders[r]
                for r in reversed(st.order_seq)
                if st.orders[r].stage in ("completed", "partial", "rejected", "failed")
            ),
            None,
        )
        show = cur or last_done
        y0 = self._card(d, y, 262, "CURRENT ORDER")
        if show is None:
            d.text((30, y0 + 6), "No order yet", font=self.f_b, fill=DIM)
            d.text((30, y0 + 36), 'Send: {"cmd":"restock","items":{...}}', font=self.f_m, fill=DIM)
        else:
            stage_col = {"completed": OK, "failed": ERR, "rejected": ERR}.get(show.stage, WARN)
            d.text((30, y0 - 2), show.id, font=self.f_title, fill=FG)
            tag = STAGE_TEXT.get(show.stage, show.stage)
            tw = d.textlength(tag, font=self.f_bb)
            d.rounded_rectangle([self.w - 44 - tw, y0 + 2, self.w - 28, y0 + 30], 8, fill=stage_col)
            d.text((self.w - 36 - tw, y0 + 4), tag, font=self.f_bb, fill=(15, 15, 15))
            yy = y0 + 40
            for name, n in list(show.items.items())[:4]:
                p = show.packed.get(name, 0)
                col = ITEM_COLORS.get(name, FG)
                d.text((30, yy), f"{name.capitalize()}", font=self.f_bb, fill=FG)
                short = show.shortage.get(name, 0)
                for k in range(min(n, 10)):
                    cx, cy = 140 + k * 28, yy + 12
                    if k >= n - short:  # missing unit: crossed-out grey dot
                        self._dot(d, cx, cy, 9, (110, 110, 118), False)
                        d.line([cx - 6, cy - 6, cx + 6, cy + 6], fill=ERR, width=3)
                    else:
                        self._dot(d, cx, cy, 9, col, k < p)
                label_col = OK if p == n else (WARN if short else FG)
                d.text((self.w - 90, yy), f"{p} / {n}", font=self.f_bb, fill=label_col)
                yy += 29
            total, done = sum(show.items.values()), sum(show.packed.values())
            bw = self.w - 60
            yb = y0 + 160
            d.rounded_rectangle([30, yb, 30 + bw, yb + 14], 6, fill=(55, 60, 70))
            if total:
                d.rounded_rectangle([30, yb, 30 + int(bw * done / total), yb + 14], 6, fill=stage_col)
            if show.shortage:
                d.text(
                    (30, yb + 20),
                    self._fit(d, f"missing: {_fmt(show.shortage)}", self.f_bb, bw),
                    font=self.f_bb,
                    fill=WARN,
                )
            elif show.t_done is not None:
                d.text((30, yb + 20), f"done in {show.t_done - show.t_accept:.0f} s (sim)", font=self.f_s, fill=DIM)
            elif show.error:
                d.text((30, yb + 20), self._fit(d, show.error, self.f_s, bw), font=self.f_s, fill=ERR)

        # stations
        y = 366
        ns = max(1, len(st.stations))
        y0 = self._card(d, y, 42 + 24 * ns, "ROBOT STATIONS")
        if not st.stations:
            d.text((30, y0), f"Box: {st.box}", font=self.f_s, fill=DIM)
        for i, (sname, state) in enumerate(st.stations.items()):
            col = WARN if state != "idle" else DIM
            self._dot(d, 38, y0 + i * 24 + 10, 6, OK if state != "idle" else (90, 95, 105), True)
            d.text((52, y0 + i * 24), _station_label(sname), font=self.f_bb, fill=FG)
            d.text((190, y0 + i * 24), state, font=self.f_b, fill=col)

        # queue
        y = y + 52 + 24 * ns
        y0 = self._card(d, y, 118, "ORDERS")
        rows = [st.orders[r] for r in st.order_seq][-3:]
        if not rows:
            d.text((30, y0), "none yet", font=self.f_s, fill=DIM)
        for i, o in enumerate(rows):
            col = {"completed": OK, "failed": ERR, "rejected": ERR, "queued": DIM}.get(o.stage, WARN)
            items = ", ".join(f"{v} {k}" for k, v in o.items.items())
            d.text((30, y0 + i * 22), self._fit(d, f"{o.id}   {items}", self.f_s, 360), font=self.f_s, fill=FG)
            d.text((self.w - 150, y0 + i * 22), STAGE_TEXT.get(o.stage, o.stage)[:16], font=self.f_s, fill=col)

        # stock
        y = y + 128
        n_items = len(st.items)
        y0 = self._card(d, y, 66 + 27 * n_items, "INVENTORY  (shelves)")
        for label, x in (("on shelf", 190), ("reserved", 300), ("delivered", 420)):
            d.text((x, y0), label, font=self.f_s, fill=DIM)
        for i, name in enumerate(st.items):
            s = st.stock.get(name, {})
            yy = y0 + 24 + i * 27
            self._dot(d, 40, yy + 11, 8, ITEM_COLORS.get(name, FG), True)
            d.text((58, yy), name.capitalize(), font=self.f_bb, fill=FG)
            for key, x in zip(("on_shelf", "reserved", "shipped_total"), (190, 300, 420), strict=True):
                d.text((x + 10, yy), str(s.get(key, "-")), font=self.f_bb, fill=FG)
        y_log = y + 76 + 27 * n_items

        # socket log (as many messages as fit)
        y = y_log
        y0 = self._card(d, y, self.h - y - 16, "SOCKET MESSAGES  (-> to sim,  <- from sim)")
        fit = max(1, (self.h - 16 - y0) // 42)
        for i, (t, arrow, text, col) in enumerate(list(st.log)[-fit:]):
            yy = y0 + i * 42
            d.text((30, yy), f"{t:6.1f}s {arrow}", font=self.f_m, fill=DIM)
            # two lines per message
            line1 = self._fit(d, text, self.f_m, self.w - 140)
            rest = text[len(line1) :] if not line1.endswith("...") else ""
            if line1.endswith("..."):
                cut = line1[:-3]
                line1, rest = cut, text[len(cut) :]
            d.text((110, yy), line1, font=self.f_m, fill=col)
            if rest:
                d.text((110, yy + 17), self._fit(d, rest, self.f_m, self.w - 140), font=self.f_m, fill=col)
        return img

    def caption(self, scene: Image.Image, st: OverlayState) -> None:
        """The caption at the bottom of the scene: a smaller font for long text, and "..." if it still does not fit."""
        d = ImageDraw.Draw(scene, "RGBA")
        x0, pad = 30, 20
        room = scene.width - 2 * x0 - 2 * pad
        text = st.caption
        font = self.f_cap
        for size in (30, 26, 22, 18):
            font = _font("bold", size)
            if d.textlength(text, font=font) <= room:
                break
        else:
            while text and d.textlength(text + "…", font=font) > room:
                text = text[:-1]
            text = text.rstrip(" ,:") + "…"
        tw = d.textlength(text, font=font)
        d.rounded_rectangle([x0, scene.height - 86, x0 + tw + 2 * pad, scene.height - 30], 12, fill=(15, 17, 20, 200))
        d.text((x0 + pad, scene.height - 58), text, font=font, fill=st.caption_color, anchor="lm")

    def compose(self, scene_rgb: np.ndarray, st: OverlayState) -> np.ndarray:
        scene = Image.fromarray(scene_rgb)
        self.caption(scene, st)
        out = Image.new("RGB", (scene.width + self.w, max(scene.height, self.h)), BG)
        out.paste(scene, (0, 0))
        out.paste(self.panel(st), (scene.width, 0))
        return np.asarray(out)
