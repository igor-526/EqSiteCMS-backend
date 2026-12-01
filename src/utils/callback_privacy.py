import logging
from typing import Any

import sentry_sdk
from fastapi import FastAPI
from sentry_sdk import Client
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import Message, Receive, Scope, Send

from core.protocols.callback_privacy import (
    callback_sensitive,
    is_callback_path,
    is_callback_url,
)


class _SafeLogFields(dict):
    def __setitem__(self, key: str, value: Any) -> None:
        # Logger.makeRecord adds arbitrary extra after the record factory runs.
        # Drop those fields too, rather than leaving a second JSON/Sentry copy.
        if key in self:
            super().__setitem__(key, value)


def _callback_log_args(value: Any) -> bool:
    if isinstance(value, dict):
        return is_callback_path(str(value.get("path", ""))) or any(
            _callback_log_args(item) for item in value.values()
        )
    if isinstance(value, (list, tuple)):
        return any(_callback_log_args(item) for item in value)
    return is_callback_url(value)


def configure_callback_logging() -> None:
    old_factory = logging.getLogRecordFactory()
    if getattr(old_factory, "_callback_guard", False):
        return

    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        # Uvicorn ASGI trace/access records can be emitted outside __call__.
        # Inspect structured args, never stringify request/body/exception data.
        if callback_sensitive.get() or (
            args
            and str(args[0]).startswith(("uvicorn.", "httpx", "httpcore."))
            and _callback_log_args(args[4:6])
        ):
            if args and args[0] == "uvicorn.access":
                values = args[5] if len(args) > 5 else ()
                status = values[-1] if isinstance(values, tuple) and values else 500
                if not isinstance(status, int) or not 100 <= status <= 599:
                    status = 500
                # AccessFormatter requires five args even for redacted records.
                # Breaking its shape would cause logging.handleError to dump a
                # traceback (including the active callback exception) to stderr.
                record = logging.LogRecord(
                    "uvicorn.access",
                    logging.INFO,
                    "",
                    0,
                    '%s - "%s %s HTTP/%s" %d',
                    (
                        "redacted",
                        "CALLBACK_DIAGNOSTIC_REDACTED",
                        "/api/callback_requests/{redacted}",
                        "1.1",
                        status,
                    ),
                    None,
                )
            else:
                record = logging.LogRecord(
                    "callback",
                    logging.INFO,
                    "",
                    0,
                    "CALLBACK_DIAGNOSTIC_REDACTED",
                    (),
                    None,
                )
            record.__dict__ = _SafeLogFields(record.__dict__)
            return record
        return old_factory(*args, **kwargs)

    factory._callback_guard = True  # type: ignore[attr-defined]
    logging.setLogRecordFactory(factory)


class CallbackPrivacyFastAPI(FastAPI):
    """Boundary before Starlette/Sentry, not a middleware inside their hooks."""

    def __init__(self, *, callback_cms_origins: list[str], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._callback_origins = frozenset(callback_cms_origins)
        # Empty DSN is deliberate: None would fall back to SENTRY_DSN env.
        # Active but non-recording client prevents fallback to the global client.
        self._callback_sentry = Client(
            dsn="",
            default_integrations=False,
            auto_enabling_integrations=False,
            integrations=[],
            traces_sample_rate=0.0,
            send_default_pii=False,
            max_request_body_size="never",
            include_local_variables=False,
        )
        configure_callback_logging()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not is_callback_path(scope["path"]):
            await super().__call__(scope, receive, send)
            return
        token = callback_sensitive.set(True)
        started = False
        failed = False

        async def private_send(message: Message) -> None:
            nonlocal started, failed
            if message["type"] == "http.response.start":
                started = True
                failed = message["status"] >= 300
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["X-Accel-Buffering"] = "no"
                if failed:
                    body = self._error_body(message["status"])
                    # Never forward reflected exception headers/location/cookies.
                    safe_headers = [
                        (key, value)
                        for key, value in message["headers"]
                        if key.lower().startswith(b"access-control-")
                        or key.lower() == b"vary"
                        or (key.lower() == b"www-authenticate" and value == b"Bearer")
                    ]
                    message["headers"] = safe_headers
                    headers = MutableHeaders(scope=message)
                    headers["Content-Type"] = "application/json"
                    headers["Content-Length"] = str(len(body))
                    headers["Cache-Control"] = "no-store"
                    headers["X-Accel-Buffering"] = "no"
                    if "access-control-allow-origin" not in headers:
                        headers.update(self._failure_cors(scope))
                    await send(message)
                    await send({"type": "http.response.body", "body": body})
                    return
            elif message["type"] == "http.response.body" and failed:
                return
            await send(message)

        try:
            with (
                sentry_sdk.isolation_scope() as isolation,
                sentry_sdk.new_scope() as current,
            ):
                isolation.clear()
                current.clear()
                isolation.set_client(self._callback_sentry)
                current.set_client(self._callback_sentry)
                try:
                    await super().__call__(scope, receive, private_send)
                except Exception:
                    # ServerErrorMiddleware may have already sent debug output;
                    # private_send replaced it. Do not re-raise into Uvicorn/SDK.
                    if not started:
                        response = JSONResponse(
                            {"detail": "CALLBACK_INTERNAL_ERROR"},
                            status_code=500,
                            headers=self._failure_cors(scope),
                        )
                        await response(scope, receive, private_send)
        finally:
            callback_sensitive.reset(token)

    @staticmethod
    def _error_body(status: int) -> bytes:
        code = (
            "CALLBACK_INTERNAL_ERROR" if status >= 500 else "CALLBACK_REQUEST_REJECTED"
        )
        return ('{"detail":"' + code + '"}').encode()

    def _failure_cors(self, scope: Scope) -> dict[str, str]:
        origin = Headers(scope=scope).get("origin")
        if origin in self._callback_origins:
            return {
                "Access-Control-Allow-Origin": str(origin),
                "Access-Control-Allow-Credentials": "true",
                "Vary": "Origin",
            }
        if origin and (
            (scope["method"] == "POST" and scope["path"] == "/api/callback_requests")
            or (
                scope["method"] == "GET"
                and scope["path"] == "/api/callback_requests/statuses"
            )
        ):
            return {"Access-Control-Allow-Origin": "*"}
        return {}
