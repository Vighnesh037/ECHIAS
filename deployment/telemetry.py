"""Bounded, metadata-only measurements for the local ASGI services."""
from collections import Counter, deque
from hmac import compare_digest
import os
from time import perf_counter

from starlette.responses import JSONResponse


class MeasuredService:
    def __init__(self, app, name):
        self.app = app
        self.name = name
        self.counts = Counter()
        self.recent = deque(maxlen=32)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/health":
            return await self.app(scope, receive, send)
        if scope["path"] == "/ops/metrics":
            expected = os.getenv("ECHIAS_METRICS_TOKEN", "").encode()
            supplied = dict(scope["headers"]).get(b"authorization", b"")
            if scope["method"] != "GET" or not expected or not compare_digest(supplied, b"Bearer " + expected):
                result = JSONResponse({"detail": "Operator credential required"}, status_code=403)
            else:
                result = JSONResponse({"service": self.name, "responses": dict(self.counts), "recent": list(self.recent)})
            result.headers["Cache-Control"] = "no-store"
            return await result(scope, receive, send)

        started = perf_counter()
        status = 500
        finished = False
        first_body = None

        async def observe(message):
            nonlocal status, finished, first_body
            await send(message)
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body":
                if message.get("body") and first_body is None:
                    first_body = round((perf_counter() - started) * 1000, 2)
                finished = not message.get("more_body", False)

        try:
            await self.app(scope, receive, observe)
        finally:
            outcome = f"{status // 100}xx" if finished else "interrupted"
            self.counts[outcome] += 1
            self.recent.append({"outcome": outcome, "first_body_ms": first_body,
                                "duration_ms": round((perf_counter() - started) * 1000, 2)})
