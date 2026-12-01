from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from depends.services import get_callback_request_service, get_current_user
from main import app

MARKER = "synthetic-private-contact-privacy"


@pytest.fixture
def private_gateway():
    service = AsyncMock()
    app.dependency_overrides[get_callback_request_service] = lambda: service
    app.dependency_overrides[get_current_user] = lambda: AsyncMock()
    try:
        yield TestClient(app, raise_server_exceptions=False), service
    finally:
        app.dependency_overrides.clear()


def test_unexpected_callback_error_does_not_expose_debug_body(private_gateway):
    client, service = private_gateway
    service.list.side_effect = RuntimeError(MARKER)
    response = client.get("/api/callback_requests", params={"name": MARKER})
    assert response.status_code == 500
    assert MARKER not in response.text
    assert response.headers.get("cache-control") == "no-store"


def test_callback_validation_never_reflects_extra_field_name(private_gateway):
    client, _ = private_gateway
    response = client.patch(
        "/api/callback_requests/11111111-1111-4111-8111-111111111111/status",
        json={"status": 2, MARKER: MARKER},
    )
    assert response.status_code == 422
    assert MARKER not in response.text
    assert response.headers.get("cache-control") == "no-store"


@pytest.mark.parametrize(
    "origin", [None, "https://consumer.example", "http://localhost:3000"]
)
@pytest.mark.parametrize("code", [400, 401, 403, 404, 422, 502, 503])
def test_callback_errors_safe_no_store_preserve_status_cors(
    private_gateway, origin, code
):
    from starlette.exceptions import HTTPException

    client, service = private_gateway
    service.list.side_effect = HTTPException(
        code, detail=MARKER, headers={"Location": MARKER, "X-Input": MARKER}
    )
    response = client.get(
        "/api/callback_requests",
        params={"name": MARKER},
        headers={"Origin": origin} if origin else {},
    )
    assert response.status_code == code
    assert MARKER not in response.text and MARKER not in str(dict(response.headers))
    assert response.headers["cache-control"] == "no-store"
    if origin == "http://localhost:3000":
        assert response.headers["access-control-allow-origin"] == origin
        assert response.headers["access-control-allow-credentials"] == "true"
    else:
        assert "access-control-allow-origin" not in response.headers


def test_callback_contacts_transit_without_cache_or_diagnostics(
    private_gateway, caplog
):
    import logging
    from datetime import datetime, timezone
    from core.schemas.callbackrequest import (
        CallbackRequestOutDto,
        CallbackRequestPageOutDto,
    )
    from uuid import uuid4

    client, service = private_gateway

    async def transit(**kwargs):
        try:
            raise RuntimeError(MARKER)
        except RuntimeError:
            logging.getLogger(MARKER).warning(
                "input=%s", MARKER, exc_info=True, extra={"payload": MARKER}
            )
        return CallbackRequestPageOutDto(
            items=[
                CallbackRequestOutDto(
                    id=uuid4(),
                    name=MARKER,
                    phone=MARKER,
                    comment=MARKER,
                    created_at=datetime.now(timezone.utc),
                )
            ],
            total=1,
            limit=50,
            offset=0,
        )

    service.list.side_effect = transit
    with caplog.at_level(logging.DEBUG):
        response = client.get("/api/callback_requests", params={"name": MARKER})
    assert response.status_code == 200
    assert response.json()["items"][0]["phone"] == MARKER  # explicit permitted transit
    assert response.headers["cache-control"] == "no-store"
    assert MARKER not in repr([r.__dict__ for r in caplog.records])


@pytest.mark.parametrize(
    "path",
    [
        "/api/callback_requests",
        "/api/callback_requests/42",
        "/api/service/callback_requests/42/status",
    ],
)
def test_uvicorn_structured_access_and_asgi_logs_are_scoped(path, caplog):
    import logging

    with caplog.at_level(logging.DEBUG):
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d',
            MARKER,
            "GET",
            path + "?phone=" + MARKER,
            "1.1",
            422,
        )
        logging.getLogger("uvicorn.asgi").debug(
            "%s [%d] Started scope=%s",
            "ASGI",
            1,
            {
                "path": path,
                "query_string": MARKER.encode(),
                "headers": [(b"x", MARKER.encode())],
            },
        )
        assert MARKER not in repr([r.__dict__ for r in caplog.records])
        logging.getLogger("uvicorn.access").info("GET /health?probe=unrelated-visible")
    assert "unrelated-visible" in caplog.text


def test_callback_boundary_does_not_change_other_routes():
    from utils.callback_privacy import CallbackPrivacyFastAPI

    demo = CallbackPrivacyFastAPI(callback_cms_origins=[], debug=True)

    @demo.get("/ordinary")
    async def ordinary():
        raise RuntimeError("unrelated-visible")

    response = TestClient(demo, raise_server_exceptions=False).get("/ordinary")
    assert response.status_code == 500 and "unrelated-visible" in response.text
    assert "cache-control" not in response.headers


def test_actual_sentry_sdk_disabled_before_all_callback_integrations(private_gateway):
    import logging
    import sentry_sdk
    from sentry_sdk.integrations.fastapi import FastApiIntegration
    from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration
    from sentry_sdk.transport import Transport
    from utils.configure_sentry import (
        before_send,
        before_send_transaction,
        before_breadcrumb,
    )

    class MemoryTransport(Transport):
        def __init__(self):
            super().__init__()
            self.envelopes = []

        def capture_envelope(self, envelope):
            self.envelopes.append(envelope)

    transport = MemoryTransport()
    sdk = sentry_sdk.Client(
        dsn="https://public@example.invalid/1",
        transport=transport,
        integrations=[FastApiIntegration(), SqlalchemyIntegration()],
        traces_sample_rate=1.0,
        include_local_variables=True,
        send_default_pii=True,
        max_request_body_size="always",
        before_send=before_send,
        before_send_transaction=before_send_transaction,
        before_breadcrumb=before_breadcrumb,
    )
    client, service = private_gateway

    async def fail(**kwargs):
        active = sentry_sdk.get_client()
        assert active is app._callback_sentry
        assert not active.integrations and active.transport is None
        sentry_sdk.add_breadcrumb(message=MARKER, data={"phone": MARKER})
        sentry_sdk.capture_message(MARKER)
        import httpx
        from clients.callback_service.client import CallbackServiceClient
        from core.schemas.callbackrequest import CallbackRequestQueryDto

        peer = CallbackServiceClient(
            base_url="https://callback.internal",
            service_key="unit-private-key",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200, json={"items": [], "total": 0, "limit": 50, "offset": 0}
                )
            ),
        )
        from uuid import uuid4

        await peer.list_page(
            equestrian_id=uuid4(), query=CallbackRequestQueryDto(name=MARKER)
        )
        with sentry_sdk.start_transaction(name=MARKER, sampled=True):
            logging.getLogger("test.callback").error(MARKER)
        raise RuntimeError(MARKER)

    service.list.side_effect = fail
    with sentry_sdk.isolation_scope(), sentry_sdk.new_scope() as scope:
        scope.set_client(sdk)
        response = client.get("/api/callback_requests", params={"phone": MARKER})
        assert response.status_code == 500 and MARKER not in response.text
        assert not transport.envelopes
        assert sentry_sdk.get_client() is sdk
        sentry_sdk.capture_message("unrelated-visible")
        client.get("/health")
    sdk.flush()
    assert transport.envelopes
    assert MARKER not in repr(
        [
            item.payload.json
            for envelope in transport.envelopes
            for item in envelope.items
        ]
    )
    sdk.close()


@pytest.mark.parametrize("kind", ["event", "transaction", "breadcrumb"])
def test_defensive_sentry_hooks_drop_callback_data_only(kind):
    from utils.configure_sentry import (
        before_send,
        before_send_transaction,
        before_breadcrumb,
    )
    from core.protocols.callback_privacy import callback_sensitive

    hook = {
        "event": before_send,
        "transaction": before_send_transaction,
        "breadcrumb": before_breadcrumb,
    }[kind]
    if kind == "breadcrumb":
        data = {
            "data": {"url": "https://backend/api/callback_requests?name=" + MARKER},
            "message": MARKER,
        }
    else:
        data = {
            "request": {"url": "https://backend/api/callback_requests?name=" + MARKER},
            "extra": {"phone": MARKER},
        }
    assert hook(data, {}) is None
    token = callback_sensitive.set(True)
    try:
        assert hook({"message": MARKER}, {}) is None
    finally:
        callback_sensitive.reset(token)
    assert hook({"message": "unrelated-visible"}, {}) is not None


def test_native_uvicorn_access_trace_and_debug_errors_do_not_leak():
    import os
    import socket
    import subprocess
    import sys
    import time
    from pathlib import Path
    import httpx

    # Single bounded native process; lifespan disabled, no DB/NATS/stack setup.
    code = """
import sys
from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import UUID
import uvicorn
from main import app
from depends.services import get_callback_request_service, get_current_user
from core.schemas.callbackrequest import CallbackRequestOutDto
service = AsyncMock()
marker = "synthetic-native-private-contact"
service.list.side_effect = RuntimeError(marker)
service.detail.return_value = CallbackRequestOutDto(
    id=UUID("11111111-1111-4111-8111-111111111111"), name=marker,
    phone=marker, comment=marker, created_at=datetime.now(timezone.utc))
app.dependency_overrides[get_callback_request_service] = lambda: service
app.dependency_overrides[get_current_user] = lambda: AsyncMock()
uvicorn.run(app, fd=int(sys.argv[1]), lifespan="off", log_level="trace", access_log=True)
"""
    root = Path(__file__).resolve().parents[3]
    marker = "synthetic-native-private-contact"
    env = dict(os.environ, PYTHONPATH=str(root / "src"), SENTRY_ENABLED="false")
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, "-c", code, str(listener.fileno())],
        pass_fds=(listener.fileno(),),
        cwd=root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=2
        ) as client:
            deadline = time.monotonic() + 8
            while True:
                try:
                    if client.get("/health").status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                if time.monotonic() >= deadline:
                    pytest.fail("Native privacy server not ready")
                time.sleep(0.05)
            success = client.get(
                "/api/callback_requests/11111111-1111-4111-8111-111111111111",
                params={"phone": marker},
            )
            assert success.status_code == 200 and success.json()["phone"] == marker
            assert success.headers["cache-control"] == "no-store"
            failure = client.get("/api/callback_requests", params={"name": marker})
            assert failure.status_code == 500 and marker not in failure.text
            assert failure.headers["cache-control"] == "no-store"
            legacy = client.post(
                "/api/callback_requests", content=b"{", params={"phone": marker}
            )
            assert legacy.status_code == 410 and marker not in legacy.text
    finally:
        process.terminate()
        try:
            output, _ = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            output, _ = process.communicate(timeout=2)
        listener.close()
    marker_absent = marker not in output
    assert marker_absent
    assert "CALLBACK_DIAGNOSTIC_REDACTED" in output
    assert "/health" in output  # non-callback native logging remains visible
