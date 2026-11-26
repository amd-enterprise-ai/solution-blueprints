# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Per-turn observability for assistant-server: step timings (always on) and
an opt-in full-content transcript.

Two concerns, deliberately separate:

* Timings -- metrics only (step names + milliseconds, 8-char session id). This
  is CI-safe, so it stays ON by default. One line per turn gives the latency
  breakdown (history / classify / vlm / search / responder / persist / total)
  to hunt bottlenecks without content.

* TurnTrace -- the FULL dialogue: untruncated session id, customer message,
  every action, the agent's reply, plus the same timing summary. This DOES
  contain content, so it only emits when TRACE_TRANSCRIPT is truthy and MUST
  stay off in CI/prod. Kept for local debugging and scenario runs.

Everything else in assistant-server logs metrics only, so neither of these
weakens the CI log scanner: Timings has no content, and TurnTrace is off by
default (start() returns None -> call sites stay cheap `if trace:` guards).
"""

import base64
import hashlib
import logging
import os
import time
from collections import OrderedDict
from contextlib import contextmanager, nullcontext
from typing import Optional

_ENABLED = os.getenv("TRACE_TRANSCRIPT", "false").strip().lower() in ("1", "true", "yes")

# Cumulative ("snowball") transcript: each emitted turn is appended to an
# in-memory per-session buffer and the WHOLE conversation so far is logged as
# one block. So the last transcript line always contains the full dialogue --
# no stitching turns together by hand. This is a debug aid (TRACE_TRANSCRIPT
# is off in CI/prod) and assumes a single replica; with multiple replicas each
# would hold only the turns it served.
#
# Bounded to avoid unbounded growth / OOM on a long-lived process: at most
# _MAX_TURNS per session (oldest turns drop) and _MAX_SESSIONS sessions (LRU
# eviction). A restart clears the buffer, so the snowball restarts from the
# next turn.
_MAX_TURNS = int(os.getenv("TRACE_MAX_TURNS", "50"))
_MAX_SESSIONS = int(os.getenv("TRACE_MAX_SESSIONS", "200"))
_SEP = "-" * 52  # between turns inside a block
_RULE = "═" * 52  # block footer

# session_id -> list of rendered turn bodies (oldest first). OrderedDict so the
# most-recently-touched session is easy to keep and the stalest is evicted.
_history: "OrderedDict[str, list[str]]" = OrderedDict()

# Separate logger name so the full-content transcript is trivially filterable
# (or excluded from the CI scanner's target) independent of the metrics logs.
log = logging.getLogger("assistant-server.transcript")


def _sanitize_for_log(value: Optional[str]) -> str:
    """Remove CR/LF from text before embedding in log records (log injection
    guard for user-controlled fields that land in transcript lines)."""
    return str(value or "").replace("\r", "").replace("\n", "")


def enabled() -> bool:
    return _ENABLED


def fmt_hits(products: Optional[list[dict]]) -> str:
    """Compact one-line summary of a search result set for the transcript.

    Includes matched_via (which of the 5 RRF sources hit this SKU) and its
    fused score when product-search sends them, so a transcript alone is
    enough to tell whether a run-to-run change in the top-K is coming from a
    different source mix / near-tied scores, without cross-referencing
    product-search's own logs.
    """
    if products is None:
        return "none (search degraded to plain reply)"
    if not products:
        return "0 (no matches)"
    items = []
    for p in products:
        label = f'{p.get("id", "?")} "{(p.get("title") or "").strip()}"'
        via = p.get("matched_via")
        if via:
            label += f" via={list(via)}"
        score = p.get("score")
        if isinstance(score, (int, float)):
            label += f" score={score:.4f}"
        items.append(label)
    return f"{len(products)} [{', '.join(items)}]"


def fmt_image_fingerprint(image_data_uri: Optional[str]) -> str:
    """Short content hash + byte size for an uploaded image data: URI.

    Purely diagnostic: lets a transcript confirm whether "the same file"
    uploaded across separate turns actually arrived as the same bytes at the
    server. A client-side re-encode/resize/EXIF-strip before upload (common
    on mobile browsers) would silently change the image without the customer
    noticing, which would explain run-to-run VLM/CLIP differences that have
    nothing to do with the model itself. Sha256 truncated to 12 hex chars --
    plenty to distinguish "same" vs "different" across a handful of turns
    without printing anything sensitive.
    """
    if not image_data_uri:
        return "none"
    try:
        _, _, payload = image_data_uri.partition(",")
        raw = base64.b64decode(payload) if payload else b""
    except Exception:
        return "unavailable (decode failed)"
    if not raw:
        return "unavailable (empty payload)"
    digest = hashlib.sha256(raw).hexdigest()[:12]
    return f"sha256:{digest} ({len(raw)} bytes)"


class Timings:
    """Wall-clock step timer for one turn. Metrics only -- safe to always run.

    Wall time (not CPU) is intentional: it's the latency the customer actually
    waits on a step, including I/O. Under heavy concurrency a step's number can
    inflate slightly from event-loop contention, but for dev/test bottleneck
    hunting that's fine. Repeated step names accumulate.
    """

    def __init__(self) -> None:
        self._t0 = time.perf_counter()
        self.steps: "OrderedDict[str, float]" = OrderedDict()

    @contextmanager
    def step(self, name: str):
        s = time.perf_counter()
        try:
            yield
        finally:
            self.steps[name] = self.steps.get(name, 0.0) + (time.perf_counter() - s) * 1000

    def mark(self, name: str, ms: float) -> None:
        """Record a duration measured elsewhere (e.g. reuse a node's own t0)."""
        self.steps[name] = self.steps.get(name, 0.0) + ms

    def total_ms(self) -> float:
        return (time.perf_counter() - self._t0) * 1000

    def summary(self) -> str:
        parts = " ".join(f"{k}={v:.0f}" for k, v in self.steps.items())
        return f"total={self.total_ms():.0f}ms" + (f" | {parts}" if parts else "")


class _NoTimings:
    """No-op stand-in so nodes can time unconditionally without a None check
    when a turn wasn't given a Timings (e.g. direct graph invocation in tests)."""

    def step(self, name: str):
        return nullcontext()

    def mark(self, name: str, ms: float) -> None:
        pass

    def total_ms(self) -> float:
        return 0.0

    def summary(self) -> str:
        return "total=0ms"


# Shared singleton -- all methods are stateless no-ops, so it's safe.
NO_TIMINGS = _NoTimings()


class TurnTrace:
    """Accumulates one turn's events and emits a single block at the end, so a
    scenario reads top-to-bottom even under concurrent sessions -- grep the
    session id to isolate one turn if lines from different turns interleave."""

    def __init__(self, session_id: str, user_message: str, has_image: bool = False):
        # session_id/user_message are user-controlled and are logged in
        # transcript lines. Strip CR/LF so they can't forge extra log lines.
        self.session_id = _sanitize_for_log(session_id)
        self.user_message = _sanitize_for_log(user_message)
        self.has_image = has_image
        self.route: Optional[str] = None
        self.actions: list[str] = []
        self.response: Optional[str] = None
        self.timing: Optional[str] = None

    def set_route(self, route: str) -> None:
        self.route = _sanitize_for_log(route)

    def action(self, text: str) -> None:
        self.actions.append(_sanitize_for_log(text))

    def set_response(self, response: str) -> None:
        self.response = _sanitize_for_log(response)

    def set_timing(self, summary: str) -> None:
        self.timing = _sanitize_for_log(summary)

    def _render_body(self) -> str:
        """Render just this turn (USER … TIMING), without header/footer -- the
        unit that accumulates in the session buffer."""
        tag = " [+image]" if self.has_image else ""
        lines = [f"USER{tag}: {(self.user_message or '').strip() or '(no text)'}"]
        if self.route is not None:
            lines.append(f"ROUTE: {self.route}")
        for a in self.actions:
            lines.append(f"  · {a}")
        lines.append(f"AGENT: {(self.response or '').strip()}")
        if self.timing:
            lines.append(f"TIMING: {self.timing}")
        return "\n".join(lines)

    def emit(self) -> None:
        # Append this turn to the session buffer, then log the whole
        # conversation so far as ONE atomic record (so the latest transcript
        # line is the complete dialogue up to now).
        turns = _history.get(self.session_id)
        if turns is None:
            turns = []
            _history[self.session_id] = turns
        _history.move_to_end(self.session_id)  # mark most-recently-used
        turns.append(self._render_body())
        if len(turns) > _MAX_TURNS:
            del turns[: len(turns) - _MAX_TURNS]
        while len(_history) > _MAX_SESSIONS:
            _history.popitem(last=False)  # evict stalest session

        header = f"════════ TURN  session={self.session_id} ════════"
        block = ("\n" + _SEP + "\n").join(turns)
        log.info("\n".join([header, block, _RULE]))


def start(session_id: str, user_message: str, has_image: bool = False) -> Optional[TurnTrace]:
    """Return a TurnTrace when transcript tracing is on, else None so call
    sites stay `if trace:`-guarded with ~zero overhead when off."""
    if not _ENABLED:
        return None
    return TurnTrace(session_id, user_message, has_image)
