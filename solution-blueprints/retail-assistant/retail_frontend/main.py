# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import http.server
import json
import os
import re as _re
import sys
import urllib.error
import urllib.parse
import urllib.request

SERVICE_NAME = "frontend"
ASSISTANT_SERVER_URL = os.environ.get("ASSISTANT_SERVER_URL", "http://localhost:8000")
PRODUCT_SEARCH_URL = os.environ.get("PRODUCT_SEARCH_URL", "http://localhost:8001")
# Cart lives in session-store. The storefront cart panel reads/writes it
# directly by SKU through the /api/cart* passthrough below (deterministic,
# no LLM); chat/voice cart turns go the other route (assistant-server ->
# cart_node), but both write the same session-store cart so the panel stays
# authoritative from whichever path last touched it.
SESSION_STORE_URL = os.environ.get("SESSION_STORE_URL", "http://localhost:8003")
# session_id / sku land in an internal service URL path, so validate them
# (defence against path traversal / SSRF via a crafted id).


_SESSION_ID_RE = _re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_SKU_RE = _re.compile(r"^[A-Za-z0-9._-]{1,128}$")
# What the storefront grid shows on load. There's no "list all" endpoint on
# product-search (GET /search requires a query), so we run one broad search
# instead of a curated SKU list.
CATALOG_GRID_QUERY = "summer clothing shoes accessories"
CATALOG_GRID_SIZE = 12

# Built React app (Vite `npm run build` output), copied in by the Dockerfile.
STATIC_DIR = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "dist"))


def _scan_static_files() -> dict:
    # Every servable file under STATIC_DIR, keyed by its "url/style" relative
    # path, enumerated once from the filesystem -- not derived from the
    # request. A lookup request path never gets joined into a filesystem
    # path; it's only ever used as a dict key against this fixed set, so
    # there's no path to escape STATIC_DIR with in the first place.
    files = {}
    for root, _dirs, names in os.walk(STATIC_DIR):
        for name in names:
            abs_path = os.path.join(root, name)
            rel = os.path.relpath(abs_path, STATIC_DIR).replace(os.sep, "/")
            files[rel] = abs_path
    return files


_STATIC_FILES = _scan_static_files()
_CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".woff2": "font/woff2",
    ".map": "application/json",
    ".json": "application/json",
}


class Handler(http.server.BaseHTTPRequestHandler):
    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _resolve_static_target(self, path: str) -> str | None:
        # Single-page app: unknown non-/api paths fall back to index.html so
        # a deep link or a refresh doesn't 404 -- same fallback for a request
        # path that isn't a known file (traversal segment, encoded separator,
        # or anything else that was never actually built into STATIC_DIR).
        rel = (path or "").lstrip("/") or "index.html"
        return _STATIC_FILES.get(rel) or _STATIC_FILES.get("index.html")

    def _serve_static(self, path: str) -> None:
        target = self._resolve_static_target(path)
        if target is None:
            self._send_json(503, {"detail": "frontend build not found (run npm run build)"})
            return
        ext = os.path.splitext(target)[1].lower()
        with open(target, "rb") as fh:
            payload = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", _CONTENT_TYPES.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        if path == "/health":
            self._send_json(200, {"service": SERVICE_NAME, "status": "ok"})
            return
        if not path.startswith("/api/"):
            self._serve_static(path)
            return
        if path == "/api/catalog/search":
            self._proxy_catalog_search(parsed.query)
            return
        if path.startswith("/api/catalog/static/"):
            # keep the "static/..." tail, forward it under product-search's own /static mount
            subpath = path[len("/api/catalog/") :]
            safe_subpath = self._sanitize_catalog_static_subpath(subpath)
            if not safe_subpath:
                self._send_json(400, {"detail": "invalid catalog static path"})
                return
            self._proxy_binary(f"{PRODUCT_SEARCH_URL.rstrip('/')}/{safe_subpath}")
            return
        if path == "/api/cart":
            self._proxy_cart("GET")
            return
        if path == "/api/session/context":
            self._proxy_context("GET")
            return
        self._send_json(404, {"detail": "not found"})

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/chat":
            self._proxy_json(f"{ASSISTANT_SERVER_URL}/chat")
        elif path == "/api/chat/stream":
            self._proxy_stream(f"{ASSISTANT_SERVER_URL}/chat/stream")
        elif path == "/api/cart/items":
            self._proxy_cart("POST")
        else:
            self._send_json(404, {"detail": "not found"})

    def do_PUT(self):
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith("/api/cart/items/"):
            self._proxy_cart("PUT")
        elif path == "/api/session/context":
            self._proxy_context("PUT")
        else:
            self._send_json(404, {"detail": "not found"})

    def do_DELETE(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/cart" or path.startswith("/api/cart/items/"):
            self._proxy_cart("DELETE")
        else:
            self._send_json(404, {"detail": "not found"})

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0"))
        return self.rfile.read(length) if length else b""

    def _proxy_catalog_search(self, query_string: str) -> None:
        # Browser-side default: a fixed "storefront" query, since GET /search
        # on product-search always requires "q" (no "list all" endpoint) --
        # parse properly instead of string-checking, or a request with only
        # "top_k" (no "q") silently drops the default and 422s upstream.
        params = urllib.parse.parse_qs(query_string, keep_blank_values=True)
        if not params.get("q") or not params["q"][0]:
            params["q"] = [CATALOG_GRID_QUERY]
        params.setdefault("top_k", [str(CATALOG_GRID_SIZE)])
        url = f"{PRODUCT_SEARCH_URL}/search?{urllib.parse.urlencode(params, doseq=True)}"
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                data = json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            payload = exc.read()
            self.send_response(exc.code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        except Exception as exc:  # noqa: BLE001 - proxy best-effort
            self._send_json(502, {"detail": f"product-search unreachable: {exc}"})
            return

        # product-search returns image_url pointing at its own internal
        # cluster DNS name, which the browser can't resolve -- rewrite it to
        # go back through our own /api/catalog/static passthrough instead.
        for item in data.get("results", []):
            image_url = item.get("image_url")
            if image_url:
                item["image_url"] = "/api/catalog" + urllib.parse.urlsplit(image_url).path

        self._send_json(200, data)

    def _proxy_cart(self, method: str) -> None:
        # Map /api/cart* onto session-store's /sessions/{id}/cart* endpoints.
        # session_id and sku land in the internal URL path, so both are
        # validated (and the sku re-encoded) before the request is built.
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        session_id = (qs.get("session_id") or [""])[0]
        if not _SESSION_ID_RE.fullmatch(session_id):
            self._send_json(400, {"detail": "invalid or missing session_id"})
            return
        base = f"{SESSION_STORE_URL}/sessions/{session_id}/cart"
        if path == "/api/cart":
            target = base
        elif path == "/api/cart/items":
            target = f"{base}/items"
        elif path.startswith("/api/cart/items/"):
            sku = urllib.parse.unquote(path[len("/api/cart/items/") :])
            if not _SKU_RE.fullmatch(sku):
                self._send_json(400, {"detail": "invalid sku"})
                return
            target = f"{base}/items/{urllib.parse.quote(sku, safe='')}"
        else:
            self._send_json(404, {"detail": "not found"})
            return
        body = self._read_body() if method in ("POST", "PUT") else None
        self._forward(target, method, body)

    def _proxy_context(self, method: str) -> None:
        # Maps /api/session/context onto session-store's
        # /sessions/{id}/context. Used by the UI to publish screen focus (the
        # open PDP) into the assistant's conversational state, so "what's it
        # made of?" resolves without naming the product.
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        session_id = (qs.get("session_id") or [""])[0]
        if not _SESSION_ID_RE.fullmatch(session_id):
            self._send_json(400, {"detail": "invalid or missing session_id"})
            return
        target = f"{SESSION_STORE_URL}/sessions/{session_id}/context"
        body = self._read_body() if method == "PUT" else None
        self._forward(target, method, body)

    def _forward(self, url: str, method: str, body: bytes = None) -> None:
        headers = {"Content-Type": "application/json"} if body else {}
        req = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = resp.read()
                self.send_response(resp.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
        except urllib.error.HTTPError as exc:
            payload = exc.read()
            self.send_response(exc.code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except Exception as exc:  # noqa: BLE001 - proxy best-effort
            self._send_json(502, {"detail": f"session-store unreachable: {exc}"})

    # Cache-related headers worth relaying/setting on catalog images -- these
    # are baked into the product-search image at build time and never change
    # under a running pod, so a browser that already has one should never
    # re-fetch the full ~1-2MB PNG on a re-render/re-navigation.
    _CACHE_HEADERS = ("ETag", "Last-Modified", "Accept-Ranges")

    def _copy_cache_headers(self, source_headers) -> None:
        for name in self._CACHE_HEADERS:
            value = source_headers.get(name)
            if value:
                self.send_header(name, value)
        if not source_headers.get("Cache-Control"):
            # StaticFiles doesn't set one; ETag/Last-Modified above still
            # make a later revalidation correct once max-age lapses.
            self.send_header("Cache-Control", "public, max-age=86400")

    def _sanitize_catalog_static_subpath(self, subpath: str) -> str | None:
        # subpath is user-controlled (comes straight off the request path)
        # and gets concatenated into an outbound URL to product-search --
        # constrain it to a plain "static/<asset path>" with no traversal
        # instead of forwarding it as-is (CodeQL: full-ssrf).
        if not subpath.startswith("static/"):
            return None
        # Decode once to catch encoded traversal markers like %2e%2e --
        # self.path arrives un-decoded, and product-search's own decode
        # step won't go further than this either, so one pass is enough.
        decoded = urllib.parse.unquote(subpath)
        if "\\" in decoded:
            return None
        parts = decoded.split("/")
        if any(part in ("", ".", "..") for part in parts):
            return None
        if not _re.fullmatch(r"[A-Za-z0-9._/%-]+", subpath):
            return None
        return subpath

    def _proxy_binary(self, url: str) -> None:
        headers = {}
        for name in ("If-None-Match", "If-Modified-Since"):
            value = self.headers.get(name)
            if value:
                headers[name] = value
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                self.send_response(resp.status)
                self.send_header("Content-Type", resp.headers.get("Content-Type", "application/octet-stream"))
                content_length = resp.headers.get("Content-Length")
                if content_length:
                    self.send_header("Content-Length", content_length)
                self._copy_cache_headers(resp.headers)
                self.end_headers()
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
        except urllib.error.HTTPError as exc:
            if exc.code == 304:
                self.send_response(304)
                self._copy_cache_headers(exc.headers)
                self.end_headers()
                return
            self._send_json(exc.code, {"detail": str(exc)})
        except Exception as exc:  # noqa: BLE001 - proxy best-effort
            self._send_json(502, {"detail": f"product-search unreachable: {exc}"})

    def _proxy_json(self, url: str) -> None:
        body = self._read_body()
        req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                payload = resp.read()
                self.send_response(resp.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
        except urllib.error.HTTPError as exc:
            payload = exc.read()
            self.send_response(exc.code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except Exception as exc:  # noqa: BLE001 - proxy best-effort
            self._send_json(502, {"detail": f"assistant-server unreachable: {exc}"})

    def _proxy_stream(self, url: str) -> None:
        body = self._read_body()
        req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                self.send_response(resp.status)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                while True:
                    # read1 returns as soon as any data is available (up to
                    # the cap), instead of blocking until the buffer fills --
                    # needed so each upstream token delta is forwarded as it
                    # arrives rather than batched.
                    chunk = resp.read1(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except Exception as exc:  # noqa: BLE001
            # headers may already be sent -- best effort only, connection
            # close is what actually signals "stream ended" to the browser
            try:
                self._send_json(502, {"detail": f"assistant-server unreachable: {exc}"})
            except Exception:
                # Intentionally ignore: at this point the client may already
                # have disconnected or the response may be partially sent,
                # so a fallback JSON error cannot be reliably delivered.
                pass

    def log_message(self, *args):
        pass


class Server(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # A client (browser) that already disconnected -- tab closed, nav'd
        # away, aborted an image load -- makes ANY response write raise one
        # of these, whether we were sending real data or reporting an
        # unrelated backend error. That's normal network behaviour, not an
        # application bug, so it shouldn't spam a traceback into pod logs;
        # anything else still gets logged normally.
        exc_type = sys.exc_info()[0]
        if exc_type is not None and issubclass(exc_type, (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "3000"))
    # ThreadingHTTPServer -- a streaming /api/chat/stream request must not
    # block the whole server for the duration of the LLM generation.
    Server(("0.0.0.0", port), Handler).serve_forever()
