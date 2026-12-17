"""单进程工作室登录。令牌只在内存保留，退出及服务重启后立即失效。"""

import secrets
import time
from collections import OrderedDict

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, SecretStr
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import settings
from app.core.response import ok

access_router = APIRouter(prefix="/access", tags=["access"])
_COOKIE = "drama_session"
_sessions: OrderedDict[str, float] = OrderedDict()


class Login(BaseModel):
    """仅接收单工作室密码。"""

    password: SecretStr


def _signed_in(request: Request) -> bool:
    """判断当前请求是否可访问工作台。"""
    if not settings.STUDIO_PASSWORD:
        return settings.APP_ENV == "development"
    token = request.cookies.get(_COOKIE, "")
    return _sessions.get(token, 0) > time.monotonic()


class StudioAccess:
    """原生 ASGI 中间件，保持视频范围请求和 SSE 流式传输。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """只允许匿名探活、查询登录状态和提交登录。"""
        if scope["type"] == "http":
            request = Request(scope)
            prefix = settings.API_PREFIX
            public = {
                ("GET", f"{prefix}/health"),
                ("GET", f"{prefix}/access/session"),
                ("POST", f"{prefix}/access/login"),
            }
            if (request.method, scope["path"]) not in public and not _signed_in(request):
                await JSONResponse({"detail": "请先登录"}, status_code=401)(scope, receive, send)
                return
            if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get(
                "sec-fetch-site"
            ) in {"cross-site", "same-site"}:
                await JSONResponse({"detail": "请使用同源页面"}, status_code=403)(
                    scope, receive, send
                )
                return
        await self.app(scope, receive, send)


@access_router.get("/session")
async def session_status(request: Request, response: Response) -> dict[str, object]:
    """前端只需知道是否启用登录和当前会话状态。"""
    response.headers["Cache-Control"] = "no-store"
    return ok({"enabled": bool(settings.STUDIO_PASSWORD), "authenticated": _signed_in(request)})


@access_router.post("/login")
async def sign_in(payload: Login, response: Response) -> dict[str, object]:
    """建立有期限的工作室会话，浏览器同源请求自动携带。"""
    if not settings.STUDIO_PASSWORD or not secrets.compare_digest(
        payload.password.get_secret_value().encode(), settings.STUDIO_PASSWORD.encode()
    ):
        raise HTTPException(status_code=401, detail="工作室密码错误")
    token = secrets.token_urlsafe(32)
    lifetime = settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
    while len(_sessions) >= 64:
        _sessions.popitem(last=False)
    _sessions[token] = time.monotonic() + lifetime
    response.set_cookie(
        _COOKIE,
        token,
        max_age=lifetime,
        httponly=True,
        secure=settings.APP_ENV == "production",
        samesite="strict",
    )
    return ok({"authenticated": True})


@access_router.post("/logout")
async def sign_out(request: Request, response: Response) -> dict[str, object]:
    """注销当前会话。"""
    _sessions.pop(request.cookies.get(_COOKIE, ""), None)
    response.delete_cookie(_COOKIE)
    return ok({"authenticated": False})
