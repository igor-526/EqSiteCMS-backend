import asyncio
import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from nats.js.api import PubAck
from pydantic import SecretStr, ValidationError
from starlette.requests import Request

from clients.nats.client import NatsJetstreamClient
from clients.nats.publisher import CallbackRequestEventPublisher
from core.schemas.callback_notify import CallbackNotifyInDto
from depends.publishers import get_callback_request_event_publisher
from main import app
from settings import NatsSettings, Settings, settings
from utils.callback_ip import networks, resolve_peer

PATH = "/api/service/callback_requests/notify"
KEY = "synthetic-notify-only"


@pytest.fixture
def body():
    return {
        "event_id": str(uuid4()),
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "equestrian_id": str(uuid4()),
        "callback_request_id": str(uuid4()),
        "phone": "+7 synthetic phone",
        "name": "synthetic name",
        "comment": "synthetic comment",
    }


@pytest.fixture
def notify(monkeypatch):
    monkeypatch.setattr(settings, "callback_notify_allowed_cidrs", "127.0.0.1/32")
    monkeypatch.setattr(settings, "callback_notify_service_key", SecretStr(KEY))
    monkeypatch.setattr(settings, "trusted_proxy_cidrs", "")
    client = AsyncMock(spec=NatsJetstreamClient)
    client.publish.return_value = PubAck(stream="SITE_EVENTS", seq=1)
    publisher = CallbackRequestEventPublisher(client=client, settings=NatsSettings())
    app.dependency_overrides[get_callback_request_event_publisher] = lambda: publisher
    try:
        yield TestClient(app, client=("127.0.0.1", 41000)), client
    finally:
        app.dependency_overrides.pop(get_callback_request_event_publisher, None)


@pytest.mark.parametrize("duplicate", [False, True])
def test_notify_preserves_wire_contacts_and_stable_event_id(notify, body, duplicate):
    http, nats = notify
    nats.publish.return_value = PubAck(stream="SITE_EVENTS", seq=1, duplicate=duplicate)
    for _ in range(2):
        response = http.post(PATH, json=body, headers={"X-Service-Key": KEY})
        assert response.status_code == 202
        assert response.json() == {"event_id": body["event_id"], "status": "accepted"}
        assert response.headers["cache-control"] == "no-store"
    assert nats.publish.await_count == 2
    for call in nats.publish.await_args_list:
        assert call.kwargs["subject"] == "events.site.callback.requested"
        assert call.kwargs["headers"] == {"Nats-Msg-Id": body["event_id"]}
        payload = json.loads(call.kwargs["payload"])
        expected = {k: v for k, v in body.items() if k != "event_id"}
        assert datetime.fromisoformat(
            payload.pop("occurred_at")
        ) == datetime.fromisoformat(expected.pop("occurred_at"))
        assert payload == expected


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer admin"},
        {"Cookie": "access_token=admin"},
        {"X-Service-Key": "wrong"},
        {"X-Equestrian-Service-Key": KEY},
    ],
)
def test_cms_selector_and_wrong_credentials_do_not_authorize(notify, headers):
    http, nats = notify
    response = http.post(PATH, content=b"{", headers=headers)
    assert response.status_code == 401
    nats.publish.assert_not_awaited()


def test_ip_before_key_and_body(notify, monkeypatch):
    http, nats = notify
    monkeypatch.setattr(settings, "callback_notify_allowed_cidrs", "192.0.2.1/32")
    response = http.post(
        PATH,
        content=b"{",
        headers={
            "X-Service-Key": KEY,
            "X-Forwarded-For": "192.0.2.1",
            "Forwarded": "for=192.0.2.1",
            "X-Real-IP": "192.0.2.1",
        },
    )
    assert response.status_code == 403
    nats.publish.assert_not_awaited()


@pytest.mark.parametrize(
    "changes",
    [
        {"phone": ""},
        {"phone": "p" * 64},
        {"phone": 123},
        {"phone": None},
        {"name": "n" * 128},
        {"comment": "c" * 2001},
        {"occurred_at": "2026-01-01T00:00:00"},
        {"occurred_at": "invalid"},
        {"event_id": "invalid"},
        {"equestrian_id": "invalid"},
        {"callback_request_id": "invalid"},
        {"recipients": ["private-marker"]},
        {"url": "https://private-marker.invalid"},
        {"channel": "vk"},
    ],
)
def test_closed_dto_safe_validation(notify, body, changes, caplog):
    http, nats = notify
    body.update(changes)
    response = http.post(
        PATH + "?query=private-marker", json=body, headers={"X-Service-Key": KEY}
    )
    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert "private-marker" not in response.text + caplog.text
    assert "input" not in response.text
    nats.publish.assert_not_awaited()


@pytest.mark.parametrize(
    "field",
    ["event_id", "occurred_at", "equestrian_id", "callback_request_id", "phone"],
)
def test_required_fields(notify, body, field):
    http, nats = notify
    body.pop(field)
    assert http.post(PATH, json=body, headers={"X-Service-Key": KEY}).status_code == 422
    nats.publish.assert_not_awaited()


@pytest.mark.parametrize(
    "ack", [None, PubAck(stream="WRONG", seq=1), PubAck(stream="SITE_EVENTS", seq=0)]
)
def test_missing_or_invalid_puback_is_503(notify, body, ack):
    http, nats = notify
    nats.publish.return_value = ack
    assert http.post(PATH, json=body, headers={"X-Service-Key": KEY}).status_code == 503


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("private-marker"),
        RuntimeError("https://private-marker.invalid"),
        ConnectionError("private-marker"),
    ],
)
def test_publish_failure_is_safe(notify, body, error, caplog):
    http, nats = notify
    nats.publish.side_effect = error
    response = http.post(PATH, json=body, headers={"X-Service-Key": KEY})
    assert response.status_code == 503
    assert "private-marker" not in response.text + caplog.text
    assert response.headers["cache-control"] == "no-store"


def test_optional_contacts_preserve_null_and_absent(notify, body):
    http, nats = notify
    body.pop("name")
    body["comment"] = None
    assert http.post(PATH, json=body, headers={"X-Service-Key": KEY}).status_code == 202
    payload = json.loads(nats.publish.await_args.kwargs["payload"])
    assert payload["name"] is None and payload["comment"] is None


async def test_ack_is_awaited(notify, body):
    _, nats = notify
    started, release = asyncio.Event(), asyncio.Event()

    async def publish(**kwargs):
        started.set()
        await release.wait()
        return PubAck(stream="SITE_EVENTS", seq=1)

    nats.publish.side_effect = publish
    from core.services.callback_notify import CallbackNotifyService

    service = CallbackNotifyService(
        CallbackRequestEventPublisher(client=nats, settings=NatsSettings())
    )
    task = asyncio.create_task(service.notify(CallbackNotifyInDto.model_validate(body)))
    await asyncio.wait_for(started.wait(), 1)
    assert not task.done()
    release.set()
    result = await asyncio.wait_for(task, 1)
    assert result.event_id == UUID(body["event_id"])


@pytest.mark.parametrize(
    "peer,xff,trusted,expected",
    [
        ("192.0.2.1", "127.0.0.1", "", "192.0.2.1"),
        ("::ffff:127.0.0.1", None, "", "127.0.0.1"),
        ("127.0.0.1", "192.0.2.1, 10.0.0.1", "127.0.0.1/32,10.0.0.1/32", "192.0.2.1"),
        ("127.0.0.1", None, "127.0.0.1/32", "127.0.0.1"),
    ],
)
def test_resolver(peer, xff, trusted, expected):
    headers = [] if xff is None else [(b"x-forwarded-for", xff.encode())]
    request = Request({"type": "http", "client": (peer, 1), "headers": headers})
    assert str(resolve_peer(request, networks(trusted))) == expected


@pytest.mark.parametrize(
    "headers",
    [
        [(b"x-forwarded-for", b"127.0.0.1")],
        [(b"x-forwarded-for", b"192.0.2.1,")],
        [(b"x-forwarded-for", b"unknown")],
        [(b"x-forwarded-for", b"192.0.2.1"), (b"x-forwarded-for", b"192.0.2.2")],
        [(b"forwarded", b"for=192.0.2.1")],
        [(b"x-real-ip", b"192.0.2.1")],
    ],
)
def test_ambiguous_proxy_denied(headers):
    request = Request({"type": "http", "client": ("127.0.0.1", 1), "headers": headers})
    with pytest.raises(ValueError):
        resolve_peer(request, networks("127.0.0.1/32"))


@pytest.mark.parametrize(
    "cidrs",
    ["*", "0.0.0.0/0", "::/0", "localhost", "127.0.0.1/32,", "::ffff:127.0.0.1/128"],
)
def test_invalid_config_fails_closed(cidrs):
    with pytest.raises(ValidationError):
        Settings(callback_notify_allowed_cidrs=cidrs, callback_notify_service_key=KEY)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"callback_notify_service_key": KEY},
        {"callback_notify_allowed_cidrs": "127.0.0.1/32"},
        {
            "callback_notify_allowed_cidrs": "127.0.0.1/32",
            "callback_notify_service_key": KEY,
            "service_key": KEY,
        },
        {
            "callback_notify_allowed_cidrs": "127.0.0.1/32",
            "callback_notify_service_key": KEY,
            "callback_peer_service_key": KEY,
        },
        {"trusted_proxy_cidrs": "*"},
    ],
)
def test_incomplete_or_reused_credentials_rejected(kwargs):
    with pytest.raises(ValidationError):
        Settings(**kwargs)


async def test_denied_peer_does_not_read_asgi_body(notify, monkeypatch):
    monkeypatch.setattr(settings, "callback_notify_allowed_cidrs", "192.0.2.1/32")
    messages = []

    async def receive():
        raise AssertionError("Body must not be read before guard")

    async def send(message):
        messages.append(message)

    await app(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": PATH,
            "raw_path": PATH.encode(),
            "query_string": b"",
            "root_path": "",
            "client": ("127.0.0.1", 1),
            "server": ("localhost", 80),
            "headers": [(b"content-type", b"application/json")],
        },
        receive,
        send,
    )
    assert messages[0]["status"] == 403


def test_native_socket_and_explicit_trusted_proxy(body):
    import os
    import socket
    import subprocess
    import sys
    import time
    from pathlib import Path

    import httpx

    code = """
import sys
from unittest.mock import AsyncMock
import uvicorn
from nats.js.api import PubAck
from clients.nats.client import NatsJetstreamClient
from clients.nats.publisher import CallbackRequestEventPublisher
from depends.publishers import get_callback_request_event_publisher
from settings import NatsSettings
from main import app
client = AsyncMock(spec=NatsJetstreamClient)
client.publish.return_value = PubAck(stream="SITE_EVENTS", seq=1)
publisher = CallbackRequestEventPublisher(client=client, settings=NatsSettings())
app.dependency_overrides[get_callback_request_event_publisher] = lambda: publisher
uvicorn.run(app, fd=int(sys.argv[1]), proxy_headers=False, lifespan="off", log_level="trace")
"""
    root = Path(__file__).resolve().parents[3]
    env = dict(
        os.environ,
        PYTHONPATH=str(root / "src"),
        SENTRY_ENABLED="false",
        CALLBACK_NOTIFY_ALLOWED_CIDRS="127.0.0.2/32",
        TRUSTED_PROXY_CIDRS="127.0.0.1/32",
        CALLBACK_NOTIFY_SERVICE_KEY=KEY,
    )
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
            base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=1
        ) as proxy:
            deadline = time.monotonic() + 8
            while True:
                try:
                    if proxy.get("/health").status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                if time.monotonic() > deadline:
                    pytest.fail("Native notify server not ready")
                time.sleep(0.05)
            headers = {"X-Service-Key": KEY, "X-Forwarded-For": "127.0.0.2"}
            assert proxy.post(PATH, headers=headers, json=body).status_code == 202
            assert (
                proxy.post(
                    PATH, headers={"X-Forwarded-For": "127.0.0.2"}, content=b"{"
                ).status_code
                == 401
            )
            for xff in ("127.0.0.3", "127.0.0.1", "unknown", "127.0.0.2,"):
                assert (
                    proxy.post(
                        PATH, headers=headers | {"X-Forwarded-For": xff}, content=b"{"
                    ).status_code
                    == 403
                )
        for source, expected in (("127.0.0.2", 202), ("127.0.0.3", 403)):
            transport = httpx.HTTPTransport(local_address=source, trust_env=False)
            with httpx.Client(
                transport=transport, base_url=f"http://127.0.0.1:{port}", timeout=1
            ) as raw:
                assert (
                    raw.post(PATH, headers=headers, json=body).status_code == expected
                )
    finally:
        process.terminate()
        try:
            output, _ = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            output, _ = process.communicate(timeout=2)
        listener.close()
    assert KEY not in output
    assert all(body[field] not in output for field in ("phone", "name", "comment"))
    assert "CALLBACK_DIAGNOSTIC_REDACTED" in output


def test_publication_budget_is_safe_503(notify, body):
    http, nats = notify
    cancelled = []

    async def never_ack(**kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(True)

    nats.publish.side_effect = never_ack
    response = http.post(PATH, json=body, headers={"X-Service-Key": KEY})
    assert response.status_code == 503
    assert cancelled == [True]
    nats.publish.assert_awaited_once()


def test_duplicate_service_key_denied_before_body(notify):
    http, nats = notify
    response = http.post(
        PATH, content=b"{", headers=[("X-Service-Key", KEY), ("X-Service-Key", KEY)]
    )
    assert response.status_code == 401
    nats.publish.assert_not_awaited()


def test_unconfigured_notify_is_closed(notify, monkeypatch):
    http, nats = notify
    monkeypatch.setattr(settings, "callback_notify_allowed_cidrs", "")
    monkeypatch.setattr(settings, "callback_notify_service_key", SecretStr(""))
    assert http.post(PATH, content=b"{").status_code == 403
    nats.publish.assert_not_awaited()


def test_notify_openapi_and_dto_exports():
    from core.schemas import CallbackNotifyAcceptedDto, CallbackNotifyInDto

    assert (
        CallbackNotifyAcceptedDto.model_json_schema()["additionalProperties"] is False
    )
    assert CallbackNotifyInDto.model_json_schema()["additionalProperties"] is False
    operation = app.openapi()["paths"][PATH]["post"]
    assert operation["parameters"][0]["name"] == "X-Service-Key"
    assert operation["parameters"][0]["required"] is True
    assert set(operation["responses"]) == {"202", "401", "403", "422", "503"}
