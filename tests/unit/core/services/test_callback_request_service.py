from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from core.entities.user import UserScope
from core.exceptions.auth import ForbiddenError, InvalidCredentials
from core.exceptions.base import ClientError, UnprocessableEntityError
from core.protocols.callback_service import (
    CallbackPeerError,
    CallbackServiceClientProtocol,
)
from core.schemas.callbackrequest import CallbackRequestPageOutDto
from core.schemas.users import UserOutDto
from core.services.callback_request import CallbackRequestService


def _user(role="ADMIN"):
    return UserOutDto(
        id=uuid4(),
        equestrian_id=uuid4(),
        username="unit",
        created_at=datetime.now(timezone.utc),
        scopes=[UserScope(scope_name=role, scope_description=role)],
    )


def _query(**overrides):
    return (
        dict(
            statuses=None,
            spam=None,
            created_from=None,
            created_to=None,
            name=None,
            phone=None,
            comment=None,
            sort_by="status",
            direction="asc",
            limit=50,
            offset=0,
        )
        | overrides
    )


@pytest.fixture
def deps():
    peer = AsyncMock(spec=CallbackServiceClientProtocol)
    peer.list_page.return_value = CallbackRequestPageOutDto(
        items=[], total=0, limit=50, offset=0
    )
    return CallbackRequestService(peer), peer


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["ADMIN", "SUPERUSER"])
async def test_list_actor_tenant_and_query(deps, role):
    service, peer = deps
    user = _user(role)
    result = await service.list(
        user=user,
        **_query(statuses=[1, 2], spam=[True, False], name=" иван ", phone="[0-9]+"),
    )
    assert result.total == 0
    args = peer.list_page.await_args.kwargs
    assert args["equestrian_id"] == user.equestrian_id
    assert args["query"].statuses == [1, 2]
    assert args["query"].spam == [True, False]
    assert args["query"].name == "иван"
    assert not hasattr(service, "repository")
    assert not hasattr(service, "create")


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["list", "detail", "status", "spam"])
async def test_forbidden_role_before_any_peer(deps, operation):
    service, peer = deps
    user = _user("EDITOR")
    with pytest.raises(ForbiddenError):
        if operation == "list":
            await service.list(user=user, **_query())
        elif operation == "detail":
            await service.detail(id=uuid4(), user=user)
        elif operation == "status":
            await service.set_status(id=uuid4(), status=2, user=user)
        else:
            await service.set_spam(id=uuid4(), is_spam=True, user=user)
    assert not peer.mock_calls


@pytest.mark.asyncio
@pytest.mark.parametrize("identity", [None, "not-a-uuid"])
async def test_invalid_actor_identity_never_becomes_machine_access(deps, identity):
    service, peer = deps
    user = _user().model_copy(update={"equestrian_id": identity})
    with pytest.raises(InvalidCredentials):
        await service.set_status(id=uuid4(), status=2, user=user)
    assert not peer.mock_calls


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field,value",
    [
        ("name", "("),
        ("comment", "(?=x)"),
        ("phone", "abc"),
        ("name", "x" * 129),
        ("comment", r"(a)\1"),
        ("name", "(a+)+"),
        ("comment", "(.*)*"),
    ],
)
async def test_regex_rejected_before_peer(deps, field, value):
    service, peer = deps
    with pytest.raises(UnprocessableEntityError):
        await service.list(user=_user(), **_query(**{field: value}))
    assert not peer.mock_calls


@pytest.mark.asyncio
async def test_blank_filters_and_invalid_range(deps):
    service, peer = deps
    await service.list(user=_user(), **_query(name=" ", phone=""))
    assert peer.list_page.await_args.kwargs["query"].name is None
    assert peer.list_page.await_args.kwargs["query"].phone is None
    peer.reset_mock()
    now = datetime.now(timezone.utc)
    with pytest.raises(ClientError):
        await service.list(
            user=_user(),
            **_query(created_from=now, created_to=now.replace(year=now.year - 1)),
        )
    assert not peer.mock_calls


@pytest.mark.asyncio
async def test_tenant_detail_peer_errors_have_no_fallback(deps):
    service, peer = deps
    user = _user()
    peer.detail.side_effect = CallbackPeerError(404)
    with pytest.raises(CallbackPeerError) as exc:
        await service.detail(id=uuid4(), user=user)
    assert exc.value.status_code == 404
    assert peer.detail.await_args.kwargs["equestrian_id"] == user.equestrian_id
    assert len(peer.mock_calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("machine", [True, False])
async def test_narrow_mutations_delegate_tenant_or_machine(deps, machine):
    service, peer = deps
    user = None if machine else _user()
    id = uuid4()
    await service.set_status(id=id, status=2, user=user)
    await service.set_spam(id=id, is_spam=True, user=user)
    expected = None if user is None else user.equestrian_id
    peer.set_status.assert_awaited_once_with(id=id, status=2, equestrian_id=expected)
    peer.set_spam.assert_awaited_once_with(id=id, is_spam=True, equestrian_id=expected)


@pytest.mark.asyncio
async def test_delivery_only_true_and_status_registry(deps):
    service, peer = deps
    id = uuid4()
    await service.confirm_delivery(id=id, delivered=True)
    peer.confirm_delivery.assert_awaited_once_with(id=id)
    with pytest.raises(ClientError):
        await service.confirm_delivery(id=id, delivered=False)
    assert peer.confirm_delivery.await_count == 1
    assert await service.statuses() is peer.statuses.return_value
