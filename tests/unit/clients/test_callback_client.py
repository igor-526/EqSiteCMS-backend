import logging
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest

from clients.callback_service.client import CallbackServiceClient
from core.protocols.callback_service import CallbackPeerError
from core.schemas.callbackrequest import CallbackRequestQueryDto


def payload(id=None):
    return dict(
        id=str(id or uuid4()),
        name="synthetic-name",
        phone="synthetic-phone",
        comment="synthetic-comment",
        status=2,
        is_spam=False,
        notifications_delivered=True,
        created_at="2026-01-01T00:00:00Z",
        updated_at=None,
    )


def client(handler, **kwargs):
    config = (
        dict(
            base_url="https://callback.internal",
            service_key="unit-peer-key",
            transport=httpx.MockTransport(handler),
        )
        | kwargs
    )
    return CallbackServiceClient(**config)


@pytest.mark.asyncio
async def test_fixed_http_options_no_proxy_redirect_or_credential_forwarding():
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json=[dict(id=1, name="Новая", color="#1677FF")])

    peer = client(handle)
    original = httpx.AsyncClient
    with patch(
        "clients.callback_service.client.httpx.AsyncClient", wraps=original
    ) as factory:
        assert (await peer.statuses())[0].id == 1
    args = factory.call_args.kwargs
    assert args["trust_env"] is False and args["follow_redirects"] is False
    assert args["verify"] is True
    assert args["timeout"] == httpx.Timeout(4)
    request = requests[0]
    assert (
        str(request.url) == "https://callback.internal/api/callback_requests/statuses"
    )
    assert request.headers["x-service-key"] == "unit-peer-key"
    for header in (
        "cookie",
        "authorization",
        "x-equestrian-id",
        "x-equestrian-service-key",
    ):
        assert header not in request.headers


@pytest.mark.asyncio
async def test_query_aliases_repetition_encoding_page_and_tenant():
    tenant = uuid4()
    now = datetime.now(timezone.utc)

    def handle(request):
        assert request.headers["x-equestrian-id"] == str(tenant)
        q = request.url.params
        assert q.get_list("status") == ["1", "2"]
        assert q.get_list("is_spam") == ["true", "false"]
        assert q["created_at_from"] == now.isoformat() == q["created_at_to"]
        assert (
            q["name"] == "a+b&x" and q["phone"] == "[0-9]+" and q["comment"] == "звонок"
        )
        assert q["sort_by"] == "created_at" and q["direction"] == "desc"
        assert q["limit"] == "3" and q["offset"] == "2"
        assert "statuses" not in q and "spam" not in q
        return httpx.Response(
            200, json=dict(items=[payload()], total=7, limit=3, offset=2)
        )

    result = await client(handle).list_page(
        equestrian_id=tenant,
        query=CallbackRequestQueryDto(
            statuses=[1, 2],
            spam=[True, False],
            created_from=now,
            created_to=now,
            name="a+b&x",
            phone="[0-9]+",
            comment="звонок",
            sort_by="created_at",
            direction="desc",
            limit=3,
            offset=2,
        ),
    )
    assert result.total == 7 and result.items[0].notifications_delivered


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "machine,action",
    [
        (True, "status"),
        (False, "status"),
        (True, "spam"),
        (False, "spam"),
        (True, "notifications-delivered"),
    ],
)
async def test_mutation_paths_narrow_body_full_dto(machine, action):
    tenant = None if machine else uuid4()
    id = uuid4()
    body = (
        {"status": 2}
        if action == "status"
        else {"is_spam": True}
        if action == "spam"
        else {"notifications_delivered": True}
    )

    def handle(request):
        prefix = (
            "/api/service/callback_requests" if machine else "/api/callback_requests"
        )
        assert (
            request.method == "PATCH" and request.url.path == f"{prefix}/{id}/{action}"
        )
        assert request.headers.get("x-equestrian-id") == (
            str(tenant) if tenant else None
        )
        import json

        assert json.loads(request.content) == body
        return httpx.Response(200, json=payload(id))

    peer = client(handle)
    if action == "status":
        result = await peer.set_status(id=id, status=2, equestrian_id=tenant)
    elif action == "spam":
        result = await peer.set_spam(id=id, is_spam=True, equestrian_id=tenant)
    else:
        result = await peer.confirm_delivery(id=id)
    assert (
        result.id == id
        and result.phone == "synthetic-phone"
        and result.comment == "synthetic-comment"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code,expected",
    [
        (301, 502),
        (302, 502),
        (307, 502),
        (400, 400),
        (401, 401),
        (403, 502),
        (404, 404),
        (422, 422),
        (429, 502),
        (500, 502),
        (503, 503),
    ],
)
async def test_peer_status_mapping_no_redirect_retry_or_reflection(code, expected):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(
            code,
            text="synthetic-contact-secret",
            headers={"Location": "https://external.example"},
        )

    with pytest.raises(CallbackPeerError) as exc:
        await client(handle).detail(id=uuid4(), equestrian_id=uuid4())
    assert exc.value.status_code == expected and len(calls) == 1
    assert "synthetic" not in str(exc.value) and "https" not in str(exc.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [401, 403, 404, 422])
async def test_registry_peer_auth_and_invalid_route_are_configuration_errors(code):
    with pytest.raises(CallbackPeerError) as exc:
        await client(lambda _: httpx.Response(code)).statuses()
    assert exc.value.status_code == 502


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [httpx.ConnectError, httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError],
)
async def test_transport_tls_timeout_failures_safe_no_mutation_retry(error):
    calls = []

    def handle(request):
        calls.append(request)
        raise error("synthetic-contact-secret TLS/DNS/query", request=request)

    with pytest.raises(CallbackPeerError) as exc:
        await client(handle).set_status(id=uuid4(), status=2, equestrian_id=None)
    assert exc.value.status_code == 502 and len(calls) == 1
    assert exc.value.__suppress_context__ and "synthetic" not in str(exc.value)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body", [b"not json", b"null", b"[]", b"{}", b'{"id":"not-uuid"}']
)
async def test_malformed_json_dto_fail_closed(body):
    with pytest.raises(CallbackPeerError) as exc:
        await client(lambda _: httpx.Response(200, content=body)).detail(
            id=uuid4(), equestrian_id=uuid4()
        )
    assert exc.value.status_code == 502


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        {"status": "2"},
        {"created_at": "bad"},
        {"created_at": "2026-01-01T00:00:00"},
        {"id": str(uuid4())},
    ],
)
async def test_invalid_peer_field_types_dates_or_wrong_identity(change):
    id = uuid4()
    with pytest.raises(CallbackPeerError):
        await client(lambda _: httpx.Response(200, json=payload(id) | change)).detail(
            id=id, equestrian_id=uuid4()
        )


@pytest.mark.asyncio
async def test_missing_full_dto_field_is_not_silently_defaulted():
    id = uuid4()
    data = payload(id)
    data.pop("status")
    with pytest.raises(CallbackPeerError):
        await client(lambda _: httpx.Response(200, json=data)).detail(
            id=id, equestrian_id=uuid4()
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "config",
    [
        {"base_url": ""},
        {"base_url": "https://user:password@host"},
        {"base_url": "https://host?phone=secret"},
        {"base_url": "https://host#fragment"},
        {"base_url": "https://host/prefix"},
        {"base_url": "file:///etc/passwd"},
        {"base_url": "http://host", "production": True},
        {"service_key": ""},
        {"service_key": " key "},
        {"timeout": 0},
        {"timeout": 5},
    ],
)
async def test_invalid_configuration_fails_closed_without_http(config):
    calls = []
    with pytest.raises(CallbackPeerError):
        await client(lambda request: calls.append(request), **config).statuses()
    assert not calls


@pytest.mark.asyncio
async def test_http_library_diagnostics_are_suppressed_only_for_peer(caplog):
    marker = "synthetic-filter-secret"

    def handle(request):
        logging.getLogger("httpcore.http11").debug(marker)
        return httpx.Response(200, json=dict(items=[], total=0, limit=50, offset=0))

    with caplog.at_level(logging.DEBUG):
        await client(handle).list_page(
            equestrian_id=uuid4(), query=CallbackRequestQueryDto(name=marker)
        )
        assert marker not in caplog.text
        logging.getLogger("httpcore.http11").debug("unrelated-peer-visible")
    assert "unrelated-peer-visible" in caplog.text


@pytest.mark.asyncio
async def test_missing_peer_configuration_is_503_without_io():
    calls = []
    with pytest.raises(CallbackPeerError) as exc:
        await client(lambda request: calls.append(request), base_url="").statuses()
    assert exc.value.status_code == 503 and not calls


@pytest.mark.asyncio
async def test_total_budget_is_ten_seconds_and_timeout_is_safe(monkeypatch):
    import asyncio
    import clients.callback_service.client as module

    original = asyncio.timeout
    calls = []

    def bounded_timeout(seconds):
        assert seconds == 10
        return original(0.001)  # exercise expiry without a ten-second unit wait

    async def handle(request):
        calls.append(request)
        await asyncio.sleep(1)
        return httpx.Response(200, json=[])

    monkeypatch.setattr(module.asyncio, "timeout", bounded_timeout)
    with pytest.raises(CallbackPeerError) as exc:
        await client(handle).statuses()
    assert exc.value.status_code == 502 and len(calls) == 1
