"""The partner API's own way in: its tokens, its errors and its limits
(docs/PARTNER_API.md). Everything under /api/partner/v1 answers in one error
shape: {"error": {"code", "message", "traceId"}}."""
from __future__ import annotations

import ipaddress
import logging
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Optional, Tuple

import jwt
from fastapi import Depends, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import settings
from app.database import get_db
from app.models.hierarchy import SoftwareProduct
from app.models.partner import Partner
from app.models.partner_api import PartnerApiClient
from app.models.partner_portal import PartnerBusinessType
from app.services import api_clients

log = logging.getLogger(__name__)

TOKEN_MINUTES = 60
SCOPES = ["scan.upload", "scan.read", "scan.recheck", "scan.confirm"]
_KIND = "partner_api"


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, retry_after: Optional[int] = None):
        super().__init__(message)
        self.status, self.code, self.message, self.retry_after = status, code, message, retry_after


def error_response(status: int, code: str, message: str, trace: str, retry_after: Optional[int] = None):
    headers = {"X-Trace-Id": trace}
    if retry_after is not None:
        headers["Retry-After"] = str(max(1, retry_after))
    return JSONResponse(status_code=status, headers=headers,
                        content={"error": {"code": code, "message": message, "traceId": trace}})


def _validation_message(exc: RequestValidationError) -> str:
    parts = []
    for error in exc.errors()[:5]:
        where = ".".join(str(p) for p in error.get("loc", ()) if p not in ("body", "query", "path"))
        parts.append(f"{where}: {error.get('msg')}" if where else str(error.get("msg")))
    return "; ".join(parts) or "The request is not valid."


class PartnerRoute(APIRoute):
    def get_route_handler(self) -> Callable:
        original = super().get_route_handler()

        async def handler(request: Request):
            trace = uuid.uuid4().hex
            request.state.trace_id = trace
            try:
                response = await original(request)
            except ApiError as exc:
                return error_response(exc.status, exc.code, exc.message, trace, exc.retry_after)
            except RequestValidationError as exc:
                return error_response(400, "INVALID_REQUEST", _validation_message(exc), trace)
            except StarletteHTTPException as exc:
                code = "INVALID_REQUEST" if exc.status_code < 500 else "SERVER_ERROR"
                return error_response(exc.status_code, code, str(exc.detail), trace)
            except Exception:  # noqa: BLE001 - the caller gets a trace id, the log gets the rest
                log.exception("partner API %s %s failed, trace %s", request.method, request.url.path, trace)
                return error_response(500, "SERVER_ERROR", "Something went wrong. Try again with the same WAUID.",
                                      trace)
            response.headers["X-Trace-Id"] = trace
            return response

        return handler


# --- limits --------------------------------------------------------------------------------------

class Limiter:
    """So many calls in a window, per key. In memory: the server is one process."""

    def __init__(self):
        self._lock = threading.Lock()
        self._windows: Dict[Tuple, Tuple[float, int]] = {}

    def wait(self, key: Tuple, limit: int, seconds: float) -> Optional[int]:
        """None when the call may go ahead; otherwise how many seconds to wait."""
        moment = time.monotonic()
        with self._lock:
            if len(self._windows) > 20_000:
                self._windows = {k: w for k, w in self._windows.items() if w[0] > moment}
            ends, count = self._windows.get(key, (0.0, 0))
            if ends <= moment:
                ends, count = moment + seconds, 0
            if count >= limit:
                return max(1, int(ends - moment + 0.999))
            self._windows[key] = (ends, count + 1)
            return None

    def forget(self, key: Tuple) -> None:
        with self._lock:
            self._windows.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._windows.clear()


limiter = Limiter()

# Where our own proxy can be: this machine, or a private network beside it.
_NEAR = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                                           "::1/128", "fc00::/7")]


def hold(key: Tuple, limit: int, seconds: float, message: str) -> None:
    wait = limiter.wait(key, limit, seconds)
    if wait is not None:
        raise ApiError(429, "RATE_LIMITED", message, retry_after=wait)


def caller_ip(request: Request) -> Optional[str]:
    """Who is calling. Our own proxy, on this machine or its private network,
    says so in X-Real-IP; from anyone else that header is only a claim."""
    peer = request.client.host if request.client else None
    try:
        near = ipaddress.ip_address(peer or "")
    except ValueError:
        return peer
    stated = (request.headers.get("x-real-ip") or "").strip()
    if stated and any(near in network for network in _NEAR):
        try:
            return str(ipaddress.ip_address(stated))
        except ValueError:
            pass
    return peer


# --- tokens --------------------------------------------------------------------------------------

def make_token(client: PartnerApiClient, partner: Partner, software: SoftwareProduct,
               business_type: PartnerBusinessType) -> str:
    issued = datetime.now(timezone.utc)
    # No "sub": a person's token always has one, so this can never pass as one.
    return jwt.encode({
        "typ": _KIND, "partnerId": partner.number, "softwareId": software.number,
        "businessTypeCode": business_type.code, "apiClientId": client.id, "tokenVersion": client.token_version,
        "env": client.environment, "scope": SCOPES, "iat": issued,
        "exp": issued + timedelta(minutes=TOKEN_MINUTES)}, settings.jwt_secret, algorithm=settings.jwt_algorithm)


class ApiCaller:
    """The key a call came with, and what it stands for."""

    def __init__(self, client: PartnerApiClient, partner: Partner, software: SoftwareProduct,
                 business_type: PartnerBusinessType, ip: Optional[str]):
        self.client, self.partner, self.software = client, partner, software
        self.business_type, self.ip = business_type, ip


def api_caller(request: Request, db: Session = Depends(get_db)) -> ApiCaller:
    """The checks on every call: the token, the key, its address and its rate."""
    scheme, _, token = (request.headers.get("authorization") or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise ApiError(401, "INVALID_TOKEN", "Send the access token as Authorization: Bearer.")
    try:
        claims = jwt.decode(token.strip(), settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.ExpiredSignatureError:
        raise ApiError(401, "TOKEN_EXPIRED", "The access token has expired. Get a new one.")
    except jwt.PyJWTError:
        raise ApiError(401, "INVALID_TOKEN", "The access token is not valid.")
    client = db.get(PartnerApiClient, claims.get("apiClientId") or 0) if claims.get("typ") == _KIND else None
    if client is None:
        raise ApiError(401, "INVALID_TOKEN", "The access token is not valid.")
    reason = api_clients.stopped(db, client)
    if reason:
        raise ApiError(403, "CLIENT_DISABLED", reason)
    if claims.get("tokenVersion") != client.token_version:
        raise ApiError(401, "INVALID_TOKEN", "This access token was withdrawn. Get a new one.")
    ip = caller_ip(request)
    if not api_clients.ip_allowed(db, client, ip):
        if limiter.wait(("ip-blocked", client.id, ip), 1, 60) is None:   # logged once a minute
            api_clients.record(db, "IP_BLOCKED", client, ip=ip, reason="IP not in whitelist")
            db.commit()
        raise ApiError(403, "IP_NOT_ALLOWED", f"Calls from {ip} are not allowed for this key.")
    hold(("calls", client.id), settings.partner_rate_limit_per_minute, 60, "Too many calls for this key. Slow down.")
    software = db.get(SoftwareProduct, client.software_id)
    caller = ApiCaller(client, db.get(Partner, client.partner_id), software,
                       db.get(PartnerBusinessType, software.business_type_id), ip)
    if api_clients.used(client, ip):
        db.commit()
    return caller
