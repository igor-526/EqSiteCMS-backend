"""Регрессия production DI для загрузки фото сущностей (UT-UP-01)."""

import inspect
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Annotated, Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from core.services.photos import PhotoService
from depends import services
from depends.utils import (
    get_media_storage,
    get_media_type_validator,
    get_photo_url_builder,
    get_session,
)
from repositories import PhotoRepository

FACTORIES = [
    pytest.param(services.get_price_service, "PriceService", id="prices"),
    pytest.param(services.get_horse_service, "HorseService", id="horses"),
    pytest.param(services.get_news_service, "NewsService", id="news"),
]


@pytest.mark.parametrize("factory, constructor_name", FACTORIES)
async def test_factory_passes_photo_dependencies_by_identity(
    factory: Callable[..., Any], constructor_name: str
) -> None:
    dependencies = {
        name: MagicMock(name=name) for name in inspect.signature(factory).parameters
    }
    photo_service = dependencies.setdefault("photo_service", MagicMock())
    photo_url_builder = dependencies.setdefault("photo_url_builder", MagicMock())
    # На исходном коде новые kwargs не принимаются: вызываем реальную сигнатуру,
    # чтобы FAIL показывал потерянную зависимость, а не ошибку вызова теста.
    kwargs = {
        name: dependencies[name] for name in inspect.signature(factory).parameters
    }
    constructor = getattr(services, constructor_name)
    with patch.object(services, constructor_name, wraps=constructor) as spy:
        service = await factory(**kwargs)

    assert service.photo_service is photo_service
    assert service.photo_url_builder is photo_url_builder
    spy.assert_called_once_with(**dependencies)
    for name, dependency in dependencies.items():
        assert getattr(service, name) is dependency


@pytest.fixture
def wiring_app() -> Iterator[FastAPI]:
    app = FastAPI()
    try:
        yield app
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("factory, constructor_name", FACTORIES)
async def test_request_graph_shares_photo_service_repository_and_session(
    wiring_app: FastAPI, factory: Callable[..., Any], constructor_name: str
) -> None:
    sessions: list[MagicMock] = []
    resolved: list[tuple[Any, PhotoService]] = []
    media_storage = MagicMock(name="media_storage")
    photo_url_builder = MagicMock(name="photo_url_builder")
    media_type_validator = MagicMock(name="media_type_validator")

    async def session_override() -> AsyncIterator[MagicMock]:
        session = MagicMock(spec=AsyncSession)
        sessions.append(session)
        yield session

    wiring_app.dependency_overrides.update(
        {
            get_session: session_override,
            get_media_storage: lambda: media_storage,
            get_photo_url_builder: lambda: photo_url_builder,
            get_media_type_validator: lambda: media_type_validator,
        }
    )

    @wiring_app.get("/wiring")
    async def inspect_graph(
        service: Annotated[Any, Depends(factory)],
        photo_service: Annotated[PhotoService, Depends(services.get_photo_service)],
    ) -> dict[str, bool]:
        resolved.append((service, photo_service))
        return {"resolved": True}

    async with AsyncClient(
        transport=ASGITransport(app=wiring_app), base_url="http://test"
    ) as client:
        for request_index in range(2):
            response = await client.get("/wiring")
            assert response.status_code == 200
            assert response.json() == {"resolved": True}
            assert len(sessions) == request_index + 1
            service, photo_service = resolved[request_index]
            assert isinstance(service, getattr(services, constructor_name))
            assert service.photo_service is photo_service
            assert service.photo_repository is photo_service.photo_repository
            assert service.photo_url_builder is photo_url_builder
            assert photo_service.photo_url_builder is photo_url_builder
            assert photo_service.media_storage is media_storage
            assert photo_service.media_type_validator is media_type_validator
            for name, repository in vars(service).items():
                if name.endswith("_repository"):
                    assert repository.session is sessions[request_index]
            assert isinstance(photo_service.photo_repository, PhotoRepository)
            assert photo_service.photo_repository.session is sessions[request_index]

    # Cache общий только внутри запроса, не между запросами.
    assert resolved[0][0] is not resolved[1][0]
    assert resolved[0][1] is not resolved[1][1]
    assert resolved[0][1].photo_repository is not resolved[1][1].photo_repository
    assert sessions[0] is not sessions[1]
