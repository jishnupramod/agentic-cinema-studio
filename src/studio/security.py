"""The run's access key and the Host check: a local server that can start processes must not answer other sites."""
from __future__ import annotations

import hmac

from fastapi import Request
from fastapi.responses import JSONResponse



def key_cookie(port: int) -> str:
    """Cookies ignore ports, so each studio port gets its own cookie name."""
    return f"studio_key_{port}"


GUARDED = ("/api/", "/media/")


def _host_ok(request: Request, port: int) -> bool:
    return request.headers.get("host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")


def make_guard(key: str, port: int):
    cookie = key_cookie(port)

    async def guard(request: Request, call_next):
        if not _host_ok(request, port):
            return JSONResponse({"error": "forbidden host"}, status_code=403)
        query_key = request.query_params.get("key")
        given = query_key or request.cookies.get(cookie, "")
        if request.url.path.startswith(GUARDED) and not hmac.compare_digest(given.encode(), key.encode()):
            return JSONResponse({"error": "missing or wrong key"}, status_code=401)
        response = await call_next(request)
        if query_key and hmac.compare_digest(query_key.encode(), key.encode()):
            response.set_cookie(cookie, key, httponly=True, samesite="strict")
        return response
    return guard
