# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Small client for the restocking simulation (also usable as a library).

restock-client order orange=3 apple=2          # send an order and wait for "completed"
restock-client status
restock-client refill [apple] [--count 4]
restock-client listen                          # print all events
"""

from __future__ import annotations

import argparse
import contextlib
import json
import queue
import socket
import sys
import threading
import time
from collections.abc import Iterator
from typing import Any


class RestockClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 5555, timeout: float = 10.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.file = self.sock.makefile("rwb")
        self.hello = self._read()
        self._q: queue.Queue = queue.Queue()
        self._reader: threading.Thread | None = None

    def close(self) -> None:
        # shut the socket down first: this wakes the reader thread, which is blocked in readline() on the same
        # buffered file (closing the file first would wait for that read forever)
        with contextlib.suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)
        self.sock.close()
        if self._reader is not None:
            self._reader.join(timeout=2.0)
        with contextlib.suppress(Exception):
            self.file.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def send(self, msg: dict) -> None:
        self.file.write((json.dumps(msg) + "\n").encode())
        self.file.flush()

    def _read(self) -> dict:
        line = self.file.readline()
        if not line:
            raise ConnectionError("server closed the connection")
        return json.loads(line)

    def messages(self, timeout: float | None = None, idle_ok: bool = False) -> Iterator[dict | None]:
        """Messages from the server. With `idle_ok`, `timeout` is a poll period: None is yielded when nothing
        arrived in that time (the caller decides when to give up); otherwise it is a total deadline.

        A background thread reads the socket WITHOUT a timeout and puts the messages on a queue. (Python's
        buffered socket file cannot be read again after one read timed out: "cannot read from timed out
        object". So timeouts are taken on the queue, never on the socket.)"""
        self._start_reader()
        end = None if timeout is None or idle_ok else time.monotonic() + timeout
        while True:
            if idle_ok:
                wait = timeout
            elif end is not None:
                wait = end - time.monotonic()
                if wait <= 0:
                    raise TimeoutError("no more messages")
            else:
                wait = None
            try:
                m = self._q.get(timeout=wait)
            except queue.Empty:
                if idle_ok:
                    yield None
                    continue
                raise TimeoutError("no more messages") from None
            if isinstance(m, BaseException):
                raise m
            yield m

    def _start_reader(self) -> None:
        if self._reader is not None:
            return
        self.sock.settimeout(None)

        def run() -> None:
            try:
                while True:
                    self._q.put(self._read())
            except Exception as e:  # closed connection etc.: hand it to the consumer
                self._q.put(e)

        self._reader = threading.Thread(target=run, name="restock-client-reader", daemon=True)
        self._reader.start()

    def request(self, msg: dict, timeout: float = 10.0) -> dict:
        """Send a command and return its direct reply (events in between are skipped)."""
        self.send(msg)
        for m in self.messages(timeout):
            if m is not None and not m.get("event"):
                return m
        raise TimeoutError

    def restock(
        self,
        items: dict[str, int],
        request_id: str | None = None,
        wait: bool = True,
        timeout: float | None = 600.0,
        on_event=None,
        allow_partial: bool = True,
    ) -> dict:
        """Send an order. With wait=True, return the final message: `completed` (status complete or
        partial, with `shortage`), `failed`, or the `rejected` / `error` reply."""
        msg: dict[str, Any] = {"cmd": "restock", "items": items}
        if request_id:
            msg["request_id"] = request_id
        if not allow_partial:
            msg["allow_partial"] = False
        ack = self.request(msg)
        if ack.get("type") != "ack" or not wait:
            return ack
        rid = ack["request_id"]
        # `timeout` is the longest SILENCE about this order (s, 0/None = wait forever): the clock restarts with
        # every event of the order, so a long queue does not time out while its box is still being worked on
        last = time.monotonic()
        for m in self.messages(None if not timeout else 5.0, idle_ok=True):
            if m is None or m.get("request_id") != rid:
                if timeout and time.monotonic() - last > timeout:
                    raise TimeoutError(f"no event for order {rid} in {timeout:.0f} s (it keeps running on the server)")
                continue
            last = time.monotonic()
            if on_event:
                on_event(m)
            if m.get("type") in ("completed", "failed"):
                return m
        raise TimeoutError


def _parse_items(pairs: list[str]) -> dict[str, int]:
    out = {}
    for p in pairs:
        k, _, v = p.partition("=")
        out[k] = int(v or 1)
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5555)
    sub = ap.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("order")
    o.add_argument("items", nargs="+", help="item=count, e.g. orange=3 apple=2")
    o.add_argument("--id", dest="request_id")
    o.add_argument("--no-wait", action="store_true")
    o.add_argument("--no-partial", action="store_true", help="reject the order if any item is missing")
    o.add_argument(
        "--timeout",
        type=float,
        default=600.0,
        help="give up after this many seconds WITHOUT an event for the order (0 = wait forever; default 600). "
        "The order keeps running on the server either way.",
    )
    sub.add_parser("status")
    r = sub.add_parser("refill")
    r.add_argument("item", nargs="?")
    r.add_argument("--count", type=int)
    sub.add_parser("listen")
    sub.add_parser("ping")
    a = ap.parse_args(argv)

    def show(m):
        print(json.dumps(m), flush=True)

    with RestockClient(a.host, a.port) as c:
        if a.cmd == "order":
            try:
                res = c.restock(
                    _parse_items(a.items),
                    a.request_id,
                    wait=not a.no_wait,
                    timeout=a.timeout or None,
                    on_event=show,
                    allow_partial=not a.no_partial,
                )
            except TimeoutError as e:
                print(json.dumps({"type": "client_timeout", "error": str(e)}), flush=True)
                sys.exit(3)
            if a.no_wait or res.get("type") != "completed":
                show(res)
            # exit code: 0 complete (or ack with --no-wait), 2 partial, 1 rejected / failed / error, 3 client timeout
            if res.get("type") == "completed":
                sys.exit(0 if res.get("status") == "complete" else 2)
            sys.exit(0 if res.get("type") == "ack" else 1)
        elif a.cmd == "status":
            show(c.request({"cmd": "status"}))
        elif a.cmd == "refill":
            msg = {"cmd": "refill"}
            if a.item:
                msg["item"] = a.item
            if a.count is not None:
                msg["count"] = a.count
            show(c.request(msg))
        elif a.cmd == "ping":
            show(c.request({"cmd": "ping"}))
        elif a.cmd == "listen":
            for m in c.messages():
                show(m)


if __name__ == "__main__":
    main()
