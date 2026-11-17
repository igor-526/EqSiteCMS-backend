from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any, cast
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from core.entities.equestrian import Equestrian
from core.entities.prices import Price, PriceGroupsRelation, PricePhotos
from core.schemas.users import UserOutDto
from core.services.prices import PriceService
from depends.repositories import get_equestrian_repository
from depends.services import get_auth_service, get_price_service
from main import app


class FakeTenantPriceRepository:
    def __init__(self) -> None:
        self.items: dict[UUID, Price] = {}
        self.writes: list[str] = []
        self.lookups: list[tuple[str | UUID, UUID]] = []

    async def get_by_slug_or_id(
        self, key: str | UUID, *, equestrian_id: UUID
    ) -> Price | None:
        self.lookups.append((key, equestrian_id))
        return next(
            (
                item
                for item in self.items.values()
                if item.equestrian_id == equestrian_id
                and (item.id == key or item.slug == key)
            ),
            None,
        )

    async def find_by_name(self, name: str, *, equestrian_id: UUID) -> Price | None:
        return next(
            (
                p
                for p in self.items.values()
                if p.equestrian_id == equestrian_id and p.name == name
            ),
            None,
        )

    async def create(self, entity: Price) -> Price:
        self.items[entity.id] = entity
        self.writes.append("create")
        return entity

    async def update(self, entity: Price) -> Price:
        self.items[entity.id] = entity
        self.writes.append("update")
        return entity

    async def get_price_groups(
        self, price_id: UUID, *, equestrian_id: UUID
    ) -> list[PriceGroupsRelation]:
        return []

    async def get_price_photos(
        self, price_id: UUID, *, equestrian_id: UUID
    ) -> list[PricePhotos]:
        return []

    async def get_filtered(
        self, *, equestrian_id: UUID, **filters: Any
    ) -> tuple[list[Price], int]:
        items = [p for p in self.items.values() if p.equestrian_id == equestrian_id]
        return items, len(items)


@pytest.fixture
def price_contract() -> Iterator[
    tuple[TestClient, FakeTenantPriceRepository, UserOutDto]
]:
    tenant = Equestrian(name="Tenant", service_key="public-selector")
    user = UserOutDto(
        id=uuid4(),
        equestrian_id=tenant.id,
        username="no-price-scopes",
        created_at=datetime.now(timezone.utc),
        scopes=[],
    )
    repo = FakeTenantPriceRepository()
    service = PriceService(
        price_repository=cast(Any, repo),
        price_group_repository=AsyncMock(),
        photo_repository=AsyncMock(),
        photo_url_builder=Mock(),
    )
    tenant_repo = AsyncMock()
    tenant_repo.get_by_service_key.side_effect = lambda key: (
        tenant if key == tenant.service_key else None
    )
    auth_service = AsyncMock()
    auth_service.get_current_user.return_value = user
    previous = app.dependency_overrides.copy()
    app.dependency_overrides[get_price_service] = lambda: service
    app.dependency_overrides[get_equestrian_repository] = lambda: tenant_repo
    app.dependency_overrides[get_auth_service] = lambda: auth_service
    # Auth and tenant dependencies themselves remain real. No-cookie calls must fail.
    try:
        yield TestClient(app), repo, user
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


@pytest.mark.parametrize("selector", [False, True])
@pytest.mark.parametrize("method", ["POST", "PATCH"])
def test_pd05_anonymous_write_denied(
    price_contract: tuple[TestClient, FakeTenantPriceRepository, UserOutDto],
    selector: bool,
    method: str,
) -> None:
    client, repo, user = price_contract
    price = Price(
        name="Price", description="Original", equestrian_id=user.equestrian_id
    )
    repo.items[price.id] = price
    headers = {"X-Equestrian-Service-Key": "public-selector"} if selector else {}
    path = "/api/prices" if method == "POST" else f"/api/prices/{price.id}"
    response = client.request(
        method, path, headers=headers, json={"name": "New", "description": ""}
    )
    assert response.status_code == 401
    assert repo.writes == []
    assert price.description == "Original"


@pytest.mark.parametrize("description", ["", " \t "])
def test_pd05_authenticated_write_uses_real_service(
    price_contract: tuple[TestClient, FakeTenantPriceRepository, UserOutDto],
    description: str,
) -> None:
    client, repo, user = price_contract
    assert user.scopes == []
    client.cookies.set("access_token", "unit-auth-token")
    created = client.post(
        "/api/prices", json={"name": "New", "description": description}
    )
    assert created.status_code == 200
    assert created.json()["description"] == ""
    key = created.json()["id"]
    assert repo.items[UUID(key)].description == ""
    repo.items[UUID(key)].description = "Original"
    updated = client.patch(f"/api/prices/{key}", json={"description": description})
    assert updated.status_code == 200
    assert updated.json()["description"] == ""
    assert repo.items[UUID(key)].description == ""
    assert repo.writes == ["create", "update"]
    assert set(updated.json()) == {
        "id",
        "name",
        "slug",
        "description",
        "photos",
        "groups",
        "created_at",
        "updated_at",
    }


@pytest.mark.parametrize("by_uuid", [False, True])
def test_pd06_foreign_price_is_not_mutated(
    price_contract: tuple[TestClient, FakeTenantPriceRepository, UserOutDto],
    by_uuid: bool,
) -> None:
    client, repo, user = price_contract
    foreign = Price(
        name="Foreign", slug="foreign", description="Keep", equestrian_id=uuid4()
    )
    repo.items[foreign.id] = foreign
    before = foreign.model_dump()
    client.cookies.set("access_token", "unit-auth-token")
    key = str(foreign.id) if by_uuid else foreign.slug
    response = client.patch(f"/api/prices/{key}", json={"description": ""})
    assert response.status_code == 400
    assert response.json()["detail"] == "Цена не найдена"
    assert foreign.model_dump() == before
    assert repo.writes == []
    assert repo.lookups == [
        (foreign.id if by_uuid else foreign.slug, user.equestrian_id)
    ]


@pytest.mark.parametrize("authenticated", [False, True])
@pytest.mark.parametrize("listing", [False, True])
def test_pd07_public_and_authenticated_read(
    price_contract: tuple[TestClient, FakeTenantPriceRepository, UserOutDto],
    authenticated: bool,
    listing: bool,
) -> None:
    client, repo, user = price_contract
    price = Price(name="Price", description="", equestrian_id=user.equestrian_id)
    repo.items[price.id] = price
    foreign = Price(name="Foreign", equestrian_id=uuid4())
    repo.items[foreign.id] = foreign
    headers = {"X-Equestrian-Service-Key": "public-selector"}
    if authenticated:
        client.cookies.set("access_token", "unit-auth-token")
        headers = {"X-Equestrian-Service-Key": "ignored-for-authenticated"}
    response = client.get(
        "/api/prices" if listing else f"/api/prices/{price.id}", headers=headers
    )
    assert response.status_code == 200
    body = response.json()
    if listing:
        assert body["total"] == 1
        assert len(body["items"]) == 1
        body = body["items"][0]
    assert body["description"] == ""
    assert body["id"] == str(price.id)
    missing = client.get(f"/api/prices/{uuid4()}", headers=headers)
    assert missing.status_code == 404


@pytest.mark.parametrize("selector", [None, "invalid", " \t "])
@pytest.mark.parametrize("listing", [False, True])
def test_pd07_anonymous_missing_invalid_selector(
    price_contract: tuple[TestClient, FakeTenantPriceRepository, UserOutDto],
    selector: str | None,
    listing: bool,
) -> None:
    client, repo, _ = price_contract
    headers = {} if selector is None else {"X-Equestrian-Service-Key": selector}
    response = client.get(
        "/api/prices" if listing else f"/api/prices/{uuid4()}", headers=headers
    )
    assert response.status_code == 401
    assert repo.lookups == repo.writes == []
