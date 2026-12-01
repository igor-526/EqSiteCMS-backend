from uuid import uuid4

import pytest
from pydantic import ValidationError
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from unittest.mock import AsyncMock

from core.entities.callback_request import CallbackRequest
from core.schemas.callbackrequest import (
    CallbackRequestDeliveryInDto,
    CallbackRequestOutDto,
    CallbackRequestSpamInDto,
    CallbackRequestStatusInDto,
)
from main import app
from core.entities.equestrian import EquestrianContext
from core.exceptions.base import UnprocessableEntityError
from depends.services import (
    get_callback_request_service,
    get_current_user,
    get_read_equestrian_context,
)


def _route_methods() -> set[tuple[str, str]]:
    return {
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }


def test_all_callback_routes_registered() -> None:
    routes = _route_methods()
    expected = {
        ("POST", "/api/callback_requests"),
        ("GET", "/api/callback_requests/statuses"),
        ("GET", "/api/callback_requests"),
        ("GET", "/api/callback_requests/{id}"),
        ("PATCH", "/api/callback_requests/{id}/status"),
        ("PATCH", "/api/callback_requests/{id}/spam"),
        ("PATCH", "/api/service/callback_requests/{id}/status"),
        ("PATCH", "/api/service/callback_requests/{id}/spam"),
        ("PATCH", "/api/service/callback_requests/{id}/notifications-delivered"),
    }
    assert expected <= routes


@pytest.mark.parametrize(
    "schema,body",
    [
        (CallbackRequestStatusInDto, {"status": 2, "name": "hack"}),
        (CallbackRequestSpamInDto, {"is_spam": True, "phone": "hack"}),
        (
            CallbackRequestDeliveryInDto,
            {"notifications_delivered": True, "tenant": str(uuid4())},
        ),
    ],
)
def test_narrow_mutations_forbid_extra_fields(schema, body) -> None:
    with pytest.raises(ValidationError):
        schema.model_validate(body)


def test_public_response_does_not_expose_tenant() -> None:
    entity = CallbackRequest(equestrian_id=uuid4(), phone="123")
    response = CallbackRequestOutDto.model_validate(
        entity.model_dump(exclude={"equestrian_id"})
    )
    payload = response.model_dump()
    assert (
        "equestrian_id" not in payload
        and "tenant" not in payload
        and "service_key" not in payload
    )
    assert payload["created_at"].tzinfo is not None


def test_openapi_documents_access_boundaries() -> None:
    schema = app.openapi()
    paths = schema["paths"]
    assert paths["/api/callback_requests"]["post"].get("security") in (None, [])
    assert "/api/callback_requests/{id}" in paths
    assert "/api/service/callback_requests/{id}/notifications-delivered" in paths


@pytest.fixture
def callback_client():
    service = AsyncMock()
    user = AsyncMock()
    user.equestrian_id = uuid4()
    user.scopes = []
    app.dependency_overrides[get_callback_request_service] = lambda: service
    app.dependency_overrides[get_read_equestrian_context] = lambda: EquestrianContext(
        id=uuid4(), source="test"
    )
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield TestClient(app), service
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"phone": ""},
        {"phone": "x" * 64},
        {"phone": "1", "name": "x" * 128},
        {"phone": "1", "comment": "x" * 2001},
    ],
)
def test_callback_legacy_post_returns_410_for_any_body(callback_client, body) -> None:
    client, service = callback_client
    response = client.post("/api/callback_requests", json=body)
    assert response.status_code == 410
    assert response.headers["cache-control"] == "no-store"
    assert "location" not in response.headers
    service.create.assert_not_awaited()


@pytest.mark.parametrize("query", ["sort_by=invalid", "name=" + "x" * 129])
def test_callback_query_validation_returns_422(callback_client, query) -> None:
    client, service = callback_client
    response = client.get(f"/api/callback_requests?{query}")
    assert response.status_code == 422


def test_callback_regex_domain_error_returns_422(callback_client) -> None:
    client, service = callback_client
    service.list.side_effect = UnprocessableEntityError("Опасное выражение")
    response = client.get("/api/callback_requests?name=%28a%2B%29%2B")
    assert response.status_code == 422


@pytest.mark.parametrize("content", [b"{", b"not-json", b"", b"x" * 100_000])
@pytest.mark.parametrize(
    "origin", [None, "https://consumer.example", "http://localhost:3000"]
)
def test_legacy_raw_body_cors_no_intake(callback_client, content, origin) -> None:
    client, service = callback_client
    headers = {"Content-Type": "application/json", "Authorization": "Bearer invalid"}
    if origin is not None:
        headers["Origin"] = origin
    response = client.post("/api/callback_requests", content=content, headers=headers)
    assert response.status_code == 410
    assert response.headers["cache-control"] == "no-store"
    assert "location" not in response.headers
    if origin is None:
        assert "access-control-allow-origin" not in response.headers
    elif origin == "http://localhost:3000":
        assert response.headers["access-control-allow-origin"] == origin
        assert response.headers["access-control-allow-credentials"] == "true"
        assert "Origin" in response.headers["vary"]
    else:
        assert response.headers["access-control-allow-origin"] == "*"
        assert "access-control-allow-credentials" not in response.headers
    assert not service.mock_calls


@pytest.mark.asyncio
async def test_legacy_post_does_not_receive_body_or_resolve_dependencies() -> None:
    route = next(
        route
        for route in app.routes
        if isinstance(route, APIRoute)
        and route.path == "/api/callback_requests"
        and "POST" in route.methods
    )
    assert route.dependant.dependencies == []
    assert route.dependant.body_params == []
    messages = []

    async def receive():
        raise AssertionError("Legacy intake must not read body")

    async def send(message):
        messages.append(message)

    await app(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/callback_requests",
            "raw_path": b"/api/callback_requests",
            "query_string": b"",
            "root_path": "",
            "headers": [(b"content-type", b"application/json")],
            "client": ("127.0.0.1", 12345),
            "server": ("localhost", 80),
        },
        receive,
        send,
    )
    assert messages[0]["status"] == 410
    assert messages[-1]["type"] == "http.response.body"


def test_legacy_openapi_has_no_intake_schema() -> None:
    operation = app.openapi()["paths"]["/api/callback_requests"]["post"]
    assert operation["deprecated"] is True
    assert "requestBody" not in operation
    assert "410" in operation["responses"]


@pytest.mark.parametrize(
    "requested_headers,expected",
    [
        ("Content-Type, X-Equestrian-Service-Key", 200),
        ("X-Unknown", 400),
    ],
)
def test_legacy_preflight_preserves_contract(
    callback_client, requested_headers, expected
):
    client, service = callback_client
    response = client.options(
        "/api/callback_requests",
        headers={
            "Origin": "https://consumer.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": requested_headers,
        },
    )
    assert response.status_code == expected
    if expected == 200:
        assert response.headers["access-control-allow-origin"] == "*"
        assert response.headers["access-control-allow-methods"] == "POST, OPTIONS"
        assert response.headers["access-control-max-age"] == "600"
        assert "access-control-allow-credentials" not in response.headers
    else:
        assert "access-control-allow-origin" not in response.headers
    assert not service.mock_calls


@pytest.fixture
def gateway_client(monkeypatch):
    from datetime import datetime, timezone
    from core.entities.user import UserScope
    from core.schemas.users import UserOutDto
    from core.protocols.callback_service import CallbackServiceClientProtocol
    from depends.services import get_auth_service, get_callback_service_client
    from depends.utils import get_session
    from settings import settings

    peer = AsyncMock(spec=CallbackServiceClientProtocol)
    auth = AsyncMock()
    user = UserOutDto(
        id=uuid4(),
        equestrian_id=uuid4(),
        username="gateway-unit",
        created_at=datetime.now(timezone.utc),
        scopes=[UserScope(scope_name="ADMIN", scope_description="Admin")],
    )
    auth.get_current_user.return_value = user

    def no_database():
        raise AssertionError("Callback gateway must not resolve a local DB session")

    monkeypatch.setattr(settings, "service_key", "unit-inbound-service-key")
    app.dependency_overrides[get_callback_service_client] = lambda: peer
    app.dependency_overrides[get_auth_service] = lambda: auth
    app.dependency_overrides[get_session] = no_database
    try:
        yield TestClient(app), peer, user
    finally:
        app.dependency_overrides.clear()


def _gateway_operations(id):
    return [
        ("GET", "/api/callback_requests", None),
        ("GET", f"/api/callback_requests/{id}", None),
        ("PATCH", f"/api/callback_requests/{id}/status", {"status": 2}),
        ("PATCH", f"/api/callback_requests/{id}/spam", {"is_spam": True}),
    ]


def test_gateway_anonymous_denied_before_peer(gateway_client):
    client, peer, _ = gateway_client
    for method, path, body in _gateway_operations(uuid4()):
        assert client.request(method, path, json=body).status_code == 401
    assert not peer.mock_calls


def test_gateway_other_role_denied_before_peer(gateway_client):
    from core.entities.user import UserScope

    client, peer, user = gateway_client
    user.scopes = [UserScope(scope_name="EDITOR", scope_description="Editor")]
    for method, path, body in _gateway_operations(uuid4()):
        assert (
            client.request(
                method, path, json=body, cookies={"access_token": "unit-cookie"}
            ).status_code
            == 403
        )
    assert not peer.mock_calls


@pytest.mark.parametrize("role", ["ADMIN", "SUPERUSER"])
def test_gateway_authorized_paths_full_dto_actor_tenant_no_local_writes(
    gateway_client, role
):
    from datetime import datetime, timezone
    from core.entities.user import UserScope
    from core.schemas.callbackrequest import CallbackRequestPageOutDto

    client, peer, user = gateway_client
    user.scopes = [UserScope(scope_name=role, scope_description=role)]
    id = uuid4()
    dto = CallbackRequestOutDto(
        id=id,
        phone="synthetic-phone",
        name="synthetic-name",
        comment="synthetic-comment",
        created_at=datetime.now(timezone.utc),
    )
    peer.detail.return_value = peer.set_status.return_value = (
        peer.set_spam.return_value
    ) = dto
    peer.list_page.return_value = CallbackRequestPageOutDto(
        items=[dto], total=1, limit=50, offset=0
    )
    for method, path, body in _gateway_operations(id):
        response = client.request(
            method,
            path,
            json=body,
            cookies={"access_token": "unit-cookie"},
            headers={
                "X-Equestrian-Id": str(uuid4()),
                "X-Equestrian-Service-Key": "untrusted-selector",
            },
        )
        assert response.status_code == 200
        payload = response.json()
        item = payload["items"][0] if "items" in payload else payload
        assert set(item) == set(CallbackRequestOutDto.model_fields)
        assert item["phone"] == "synthetic-phone"
    for call in peer.mock_calls:
        assert call.kwargs["equestrian_id"] == user.equestrian_id


def test_gateway_filters_default_and_multi_value_parity(gateway_client):
    from core.schemas.callbackrequest import CallbackRequestPageOutDto

    client, peer, user = gateway_client
    peer.list_page.return_value = CallbackRequestPageOutDto(
        items=[], total=0, limit=50, offset=0
    )
    response = client.get(
        "/api/callback_requests", cookies={"access_token": "unit-cookie"}
    )
    assert response.status_code == 200
    query = peer.list_page.await_args.kwargs["query"]
    assert query.statuses is None and query.spam is None
    assert query.sort_by == "status" and query.direction == "asc"
    response = client.get(
        "/api/callback_requests?status=1&status=2&is_spam=true&is_spam=false"
        "&name=abc&phone=%5B0-9%5D%2B&comment=test&sort_by=created_at&direction=desc"
        "&limit=5&offset=2&created_at_from=2026-01-01T00:00:00Z&created_at_to=2026-01-02T00:00:00Z",
        cookies={"access_token": "unit-cookie"},
    )
    assert response.status_code == 200
    query = peer.list_page.await_args.kwargs["query"]
    assert query.statuses == [1, 2] and query.spam == [True, False]
    assert query.name == "abc" and query.phone == "[0-9]+" and query.comment == "test"
    assert (
        query.created_from < query.created_to and query.limit == 5 and query.offset == 2
    )


def test_gateway_anonymous_registry_has_no_tenant(gateway_client):
    from core.schemas.callbackrequest import CallbackRequestStatusOutDto

    client, peer, _ = gateway_client
    peer.statuses.return_value = [
        CallbackRequestStatusOutDto(id=1, name="Новая", color="#1677FF")
    ]
    assert client.get("/api/callback_requests/statuses").status_code == 200
    peer.statuses.assert_awaited_once_with()
    assert (
        client.get(
            "/api/callback_requests/statuses", cookies={"access_token": "unit-cookie"}
        ).status_code
        == 200
    )
    assert peer.statuses.await_count == 2 and peer.statuses.await_args.kwargs == {}


@pytest.mark.parametrize("code", [400, 401, 404, 422, 502, 503])
def test_gateway_peer_error_preserves_safe_status_no_fallback(gateway_client, code):
    from core.protocols.callback_service import CallbackPeerError

    client, peer, _ = gateway_client
    peer.detail.side_effect = CallbackPeerError(code)
    response = client.get(
        f"/api/callback_requests/{uuid4()}", cookies={"access_token": "unit-cookie"}
    )
    assert (
        response.status_code == code and response.headers["cache-control"] == "no-store"
    )
    assert "synthetic" not in response.text
    assert len(peer.mock_calls) == 1


@pytest.mark.parametrize(
    "action,body",
    [
        ("status", {"status": 2}),
        ("spam", {"is_spam": True}),
        ("notifications-delivered", {"notifications_delivered": True}),
    ],
)
def test_service_access_and_full_delivery_dto_no_local_writes(
    gateway_client, action, body
):
    from datetime import datetime, timezone

    client, peer, _ = gateway_client
    id = uuid4()
    url = f"/api/service/callback_requests/{id}/{action}"
    for headers in (
        {},
        {"X-Service-Key": "wrong"},
        {"Authorization": "Bearer unit"},
        {"Cookie": "access_token=unit-cookie"},
    ):
        assert client.patch(url, json=body, headers=headers).status_code == 401
    assert not peer.mock_calls
    dto = CallbackRequestOutDto(
        id=id,
        phone="synthetic-phone",
        created_at=datetime.now(timezone.utc),
        notifications_delivered=True,
    )
    peer.set_status.return_value = peer.set_spam.return_value = (
        peer.confirm_delivery.return_value
    ) = dto
    response = client.patch(
        url,
        json=body,
        headers={
            "X-Service-Key": "unit-inbound-service-key",
            "X-Equestrian-Id": str(uuid4()),
        },
    )
    assert response.status_code == 200
    assert set(response.json()) == set(CallbackRequestOutDto.model_fields)
    assert response.json()["phone"] == "synthetic-phone"
    call = peer.mock_calls[0]
    assert call.kwargs.get("equestrian_id") is None


def test_delivery_false_and_extra_fields_rejected_before_peer(gateway_client):
    client, peer, _ = gateway_client
    response = client.patch(
        f"/api/service/callback_requests/{uuid4()}/notifications-delivered",
        json={"notifications_delivered": False},
        headers={"X-Service-Key": "unit-inbound-service-key"},
    )
    assert response.status_code == 422
    for action, body in [
        ("status", {"status": 2, "name": "not-editable"}),
        ("spam", {"is_spam": True, "phone": "not-editable"}),
    ]:
        response = client.patch(
            f"/api/callback_requests/{uuid4()}/{action}",
            json=body,
            cookies={"access_token": "unit-cookie"},
        )
        assert response.status_code == 422
    assert not peer.mock_calls


def test_callback_runtime_graph_has_no_repository_producer_or_status_seeder():
    from inspect import signature
    from sqlalchemy.ext.asyncio import AsyncSession
    from utils.seeding.init_registry import _build_seeders
    from depends.services import get_callback_request_service

    assert set(signature(get_callback_request_service).parameters) == {"client"}
    for route in app.routes:
        if not isinstance(route, APIRoute) or "callback_requests" not in route.path:
            continue
        stack = [route.dependant]
        while stack:
            dependency = stack.pop()
            name = getattr(dependency.call, "__name__", "")
            assert "callback_request_repository" not in name
            if route.path != "/api/service/callback_requests/notify":
                assert "callback_request_event_publisher" not in name
            stack.extend(dependency.dependencies)
    assert [
        type(seeder).__name__ for seeder in _build_seeders(AsyncMock(spec=AsyncSession))
    ] == ["UserScopesSeeder"]


@pytest.mark.asyncio
async def test_gateway_di_uses_dedicated_config_not_inbound_key(monkeypatch):
    import depends.services as module
    from settings import settings, Settings

    captured = {}

    def factory(**kwargs):
        captured.update(kwargs)
        return AsyncMock()

    monkeypatch.setattr(module, "CallbackServiceClient", factory)
    config = Settings(
        CALLBACK_SERVICE_URL="https://callback.internal",
        CALLBACK_PEER_SERVICE_KEY="unit-outbound-key",
        CALLBACK_PEER_TIMEOUT=3,
    )
    monkeypatch.setattr(settings, "callback_service_url", config.callback_service_url)
    monkeypatch.setattr(
        settings, "callback_peer_service_key", config.callback_peer_service_key
    )
    monkeypatch.setattr(settings, "callback_peer_timeout", config.callback_peer_timeout)
    monkeypatch.setattr(settings, "service_key", "unit-INBOUND-key")
    await module.get_callback_service_client()
    assert captured["base_url"] == "https://callback.internal"
    assert captured["service_key"] == "unit-outbound-key"
    assert captured["timeout"] == 3
    assert "unit-outbound-key" not in repr(config)


@pytest.mark.parametrize(
    "machine,action",
    [
        (False, "status"),
        (False, "spam"),
        (True, "status"),
        (True, "spam"),
        (True, "notifications-delivered"),
    ],
)
def test_gateway_foreign_or_missing_mutation_is_safe_404(
    gateway_client, machine, action
):
    from core.protocols.callback_service import CallbackPeerError

    client, peer, user = gateway_client
    id = uuid4()
    method_name = {
        "status": "set_status",
        "spam": "set_spam",
        "notifications-delivered": "confirm_delivery",
    }[action]
    getattr(peer, method_name).side_effect = CallbackPeerError(404)
    prefix = "/api/service/callback_requests" if machine else "/api/callback_requests"
    body = (
        {"status": 2}
        if action == "status"
        else {"is_spam": True}
        if action == "spam"
        else {"notifications_delivered": True}
    )
    response = client.patch(
        f"{prefix}/{id}/{action}",
        json=body,
        headers={
            "X-Service-Key": "unit-inbound-service-key",
            "X-Equestrian-Id": str(uuid4()),
        },
        cookies={"access_token": "unit-cookie"},
    )
    assert response.status_code == 404
    assert len(peer.mock_calls) == 1
    assert peer.mock_calls[0].kwargs.get("equestrian_id") == (
        None if machine else user.equestrian_id
    )
