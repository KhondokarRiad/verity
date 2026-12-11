"""HTTP middleware: request ids + access log, security headers, CSRF origin check,
rate limiting and Prometheus metrics. Implemented as pure ASGI middleware (no
BaseHTTPMiddleware) so streaming responses and uploads are not buffered."""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import deque
from urllib.parse import urlparse

from prometheus_client import Counter, Histogram

from app.core.config import get_settings
from app.core.errors import FileTooLargeError
from app.core.logging import request_id_var

log = logging.getLogger("verity.http")

HTTP_REQUESTS = Counter("verity_http_requests_total", "HTTP requests", ["method", "route", "status"])
HTTP_LATENCY = Histogram("verity_http_request_seconds", "HTTP request latency", ["method", "route"],
                         buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30))

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _route_template(scope) -> str:
    route = scope.get("route")
    return getattr(route, "path", None) or "unmatched"


def _client_ip(scope, trust_proxy: bool, hops: int = 1) -> str:
    """Client address for rate limiting.

    Behind ``hops`` trusted proxies the real client is the ``hops``-th address from the *right* of
    X-Forwarded-For: entries further left were supplied by the client and can be forged."""
    if trust_proxy:
        for k, v in scope.get("headers", []):
            if k == b"x-forwarded-for":
                parts = [p.strip() for p in v.decode("latin-1").split(",") if p.strip()]
                if parts:
                    return parts[max(len(parts) - max(hops, 1), 0)]
    client = scope.get("client")
    return client[0] if client else "unknown"


async def _send_json(send, status: int, payload: dict, headers: list[tuple[bytes, bytes]] | None = None) -> None:
    body = json.dumps(payload).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
                + (headers or [])})
    await send({"type": "http.response.body", "body": body})


class SlidingWindowLimiter:
    """Per-client sliding-window limiter (in-process).

    Multiple API replicas each enforce their own window; put a shared limiter
    (gateway / Redis) in front for strict global limits."""

    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: tuple[str, str], limit: int, window: float = 60.0) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                retry = int(window - (now - q[0])) + 1
                return False, retry
            q.append(now)
            if len(self._hits) > 50_000:  # bound memory under address-spraying
                for k in list(self._hits)[:10_000]:
                    if not self._hits[k]:
                        del self._hits[k]
            return True, 0


limiter = SlidingWindowLimiter()


class VerityMiddleware:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        s = get_settings()
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        rid = headers.get("x-request-id", "")[:64] or uuid.uuid4().hex
        token = request_id_var.set(rid)
        method = scope["method"]
        path = scope.get("path", "")
        start = time.perf_counter()
        status_holder = {"status": 500}
        try:
            # --- rate limiting --------------------------------------------------
            ip = _client_ip(scope, s.trust_proxy_headers, s.proxy_hops)
            if path.startswith("/api/"):
                if path.endswith("/auth/login"):
                    bucket, limit = "login", s.login_rate_limit_per_minute
                elif method == "POST" and path.endswith("/documents"):
                    bucket, limit = "upload", s.upload_rate_limit_per_minute
                else:
                    bucket, limit = "api", s.rate_limit_per_minute
                ok, retry = limiter.allow((ip, bucket), limit)
                if not ok:
                    status_holder["status"] = 429
                    return await _send_json(send, 429, {"error": {
                        "code": "RATE_LIMITED", "message": "Too many requests - slow down and retry shortly.",
                        "request_id": rid}}, [(b"retry-after", str(retry).encode()), (b"x-request-id", rid.encode())])

            # --- CSRF: cookie-authenticated state changes must come from an allowed origin
            if method not in SAFE_METHODS and path.startswith("/api/") and "authorization" not in headers \
                    and s.cookie_name in headers.get("cookie", ""):
                origin = headers.get("origin") or headers.get("referer", "")
                host = headers.get("host", "")
                if not _origin_allowed(origin, host, s.cors_origins):
                    status_holder["status"] = 403
                    return await _send_json(send, 403, {"error": {
                        "code": "ORIGIN_REJECTED", "message": "Cross-site request rejected.", "request_id": rid}})

            # --- request size limits (uploads: per-request cap; everything else: small JSON bodies)
            if method in ("POST", "PUT", "PATCH"):
                is_upload = path.endswith("/documents")
                limit = (min(s.max_upload_bytes * s.max_files_per_upload, 4 * 1024 ** 3) if is_upload
                         else 2 * 1024 * 1024)
                declared = headers.get("content-length", "")
                if declared.isdigit() and int(declared) > limit:
                    status_holder["status"] = 413
                    return await _send_json(send, 413, {"error": {
                        "code": "REQUEST_TOO_LARGE", "message": f"Request body exceeds {limit // (1024 * 1024)} MB.",
                        "request_id": rid}})
                receive = _limited_receive(receive, limit)

            async def send_wrapper(message):
                if message["type"] == "http.response.start":
                    status_holder["status"] = message["status"]
                    hdrs = list(message.get("headers", []))
                    hdrs += [
                        (b"x-request-id", rid.encode()),
                        (b"x-content-type-options", b"nosniff"),
                        (b"x-frame-options", b"DENY"),
                        (b"referrer-policy", b"no-referrer"),
                        (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
                        (b"cross-origin-opener-policy", b"same-origin"),
                    ]
                    if not path.startswith(("/docs", "/redoc")):
                        hdrs.append((b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'"))
                    if s.cookie_secure:
                        hdrs.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                    if path.startswith("/api/") and not any(k == b"cache-control" for k, _ in hdrs):
                        hdrs.append((b"cache-control", b"no-store"))
                    message["headers"] = hdrs
                await send(message)

            await self.app(scope, receive, send_wrapper)
        finally:
            elapsed = time.perf_counter() - start
            route = _route_template(scope)
            if s.metrics_enabled and path != "/metrics":
                HTTP_REQUESTS.labels(method, route, str(status_holder["status"])).inc()
                HTTP_LATENCY.labels(method, route).observe(elapsed)
            if not path.startswith(("/api/v1/health", "/metrics")) and not (
                    method == "GET" and path.endswith("/status") and status_holder["status"] < 400):
                log.info("%s %s -> %s in %.1f ms", method, path, status_holder["status"], elapsed * 1000,
                         extra={"http": {"method": method, "path": path, "status": status_holder["status"],
                                         "ms": round(elapsed * 1000, 1)}})
            request_id_var.reset(token)


def _limited_receive(receive, limit: int):
    seen = 0

    async def wrapped():
        nonlocal seen
        message = await receive()
        if message["type"] == "http.request":
            seen += len(message.get("body", b""))
            if seen > limit:
                raise FileTooLargeError(f"Request body exceeds {limit // (1024 * 1024)} MB.",
                                        code="REQUEST_TOO_LARGE")
        return message

    return wrapped


def _origin_allowed(origin: str, host: str, allowed: list[str]) -> bool:
    if not origin:
        return False
    parsed = urlparse(origin)
    origin_base = f"{parsed.scheme}://{parsed.netloc}"
    if origin_base in allowed:
        return True
    return bool(parsed.netloc) and parsed.netloc == host
