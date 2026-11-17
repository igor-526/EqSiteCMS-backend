"""UT-UP-02..06: production routers, auth, factories and PhotoService."""

from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from core.entities.user import User, UserScope
from core.exceptions.base import ClientError
from depends import repositories as repos
from depends.utils import (
    get_media_storage,
    get_media_type_validator,
    get_photo_url_builder,
)
from main import app
from utils.security import Security


class UploadHarness:
    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.user = User(
            username="upload-admin", password="unused", equestrian_id=uuid4()
        )
        self.item = SimpleNamespace(
            id=uuid4(), equestrian_id=self.user.equestrian_id, photos=[]
        )
        self.repo = AsyncMock()
        self.users = AsyncMock()
        self.photos = AsyncMock()
        self.storage = AsyncMock()
        self.validator = MagicMock()
        self.urls = MagicMock()
        self.urls.build.side_effect = lambda path: f"https://media.example/{path}"
        self.users.get_by_username.return_value = self.user
        self.users.get_user_scopes.return_value = [
            UserScope(scope_name="ADMIN", scope_description="Admin")
        ]
        self.photos.try_create.side_effect = lambda photo: photo
        self.lookup = {
            "prices": self.repo.get_by_slug_or_id,
            "horses": self.repo.get_by_id,
            "news": self.repo.get_by_id,
        }[kind]
        self.repo.get_horse_full_info_by_id.return_value = self.item
        self.lookup.return_value = self.item
        self.relations = (
            self.repo.get_price_photos
            if kind == "prices"
            else self.repo.get_news_photos
        )
        self.relations.return_value = []
        entity_kind = {"prices": "price", "horses": "horse", "news": "news"}[kind]
        self.setter = getattr(self.repo, f"set_{entity_kind}_photos")
        self.client = TestClient(app)

    def login(self, scope: str = "ADMIN") -> None:
        self.client.cookies.set(
            "access_token", Security().create_access_token(self.user.username)
        )
        self.users.get_user_scopes.return_value = (
            []
            if scope == "empty"
            else [UserScope(scope_name=scope, scope_description="Scope")]
        )

    def post(
        self, count: int = 1, *, selector: str | None = None, metadata: bool = False
    ):
        fields: list[tuple[str, tuple[str, bytes, str] | tuple[None, str]]] = [
            ("files", (f"photo{i}.png", b"image", "image/png")) for i in range(count)
        ]
        if metadata:
            fields += [
                ("names", (None, "Custom")),
                ("descriptions", (None, "Description")),
            ]
        if not fields:
            fields = [("names", (None, "No files"))]
        return self.client.post(
            f"/api/{self.kind}/{self.item.id}/photos/upload",
            files=fields,
            headers={} if selector is None else {"X-Equestrian-Service-Key": selector},
        )

    def no_writes(self) -> None:
        self.storage.save.assert_not_awaited()
        self.photos.try_create.assert_not_awaited()
        self.setter.assert_not_awaited()


@pytest.fixture(params=["prices", "horses", "news"])
def upload(request: pytest.FixtureRequest) -> Iterator[UploadHarness]:
    h = UploadHarness(request.param)
    overrides: dict[Callable[..., Any], Callable[..., Any]] = {
        repos.get_user_repository: lambda: h.users,
        repos.get_price_repository: lambda: h.repo,
        repos.get_news_repository: lambda: h.repo,
        repos.get_horse_repository: lambda: h.repo,
        repos.get_photo_repository: lambda: h.photos,
        get_media_storage: lambda: h.storage,
        get_media_type_validator: lambda: h.validator,
        get_photo_url_builder: lambda: h.urls,
    }
    for dependency in (
        repos.get_price_group_repository,
        repos.get_horse_children_repository,
        repos.get_breed_repository,
        repos.get_coat_color_repository,
        repos.get_horse_owner_repository,
    ):
        overrides[dependency] = lambda: AsyncMock()
    previous = app.dependency_overrides.copy()
    app.dependency_overrides.update(overrides)
    try:
        yield h
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)
        h.client.close()
        assert app.dependency_overrides == previous


@pytest.mark.parametrize("count", [1, 20])
def test_upload_production_flow(upload: UploadHarness, count: int) -> None:
    upload.login()
    response = upload.post(count, metadata=True)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["errors"] is None
    assert len(payload["photos"]) == count
    for photo in payload["photos"]:
        assert set(photo) == {"id", "is_main", "url"}
        assert photo["is_main"] is False
        assert photo["url"].startswith("https://media.example/")
    created = [call.args[0] for call in upload.photos.try_create.await_args_list]
    assert created[0].name == "Custom"
    assert created[0].description == "Description"
    if count > 1:
        assert created[1].name == "photo1"
    assert all(photo.equestrian_id == upload.user.equestrian_id for photo in created)
    assert upload.storage.save.await_count == count
    assert upload.setter.await_count == count
    assert upload.lookup.await_args.kwargs["equestrian_id"] == upload.user.equestrian_id


@pytest.mark.parametrize(
    "credentials, expected",
    [
        ("anonymous", 401),
        ("invalid", 401),
        ("empty", 403),
        ("SEO", 403),
        ("ADMIN", 200),
        ("SUPERUSER", 200),
        ("DEVELOPER", 200),
    ],
)
def test_upload_access(upload: UploadHarness, credentials: str, expected: int) -> None:
    if credentials == "invalid":
        upload.client.cookies.set("access_token", "invalid")
    elif credentials != "anonymous":
        upload.login(credentials)
    response = upload.post(selector="foreign-selector")
    assert response.status_code == expected, response.text
    if expected != 200:
        upload.no_writes()
        upload.lookup.assert_not_awaited()
    if expected == 401:
        assert response.headers["WWW-Authenticate"] == "Bearer"
        assert response.json() == {"detail": "Неверный логин или пароль"}


@pytest.mark.parametrize("resource", ["missing", "foreign"])
@pytest.mark.parametrize("scope", ["ADMIN", "SUPERUSER", "DEVELOPER"])
def test_upload_tenant_fail_closed(
    upload: UploadHarness, resource: str, scope: str
) -> None:
    upload.login(scope)
    if resource == "missing":
        upload.lookup.return_value = None
    else:
        # Defensive repository double violates the scoped result contract.
        upload.item.equestrian_id = uuid4()
    response = upload.post(selector="foreign-selector")
    assert response.status_code == 404, response.text
    upload.no_writes()
    assert upload.lookup.await_count == 1
    assert upload.lookup.await_args.kwargs["equestrian_id"] == upload.user.equestrian_id
    upload.relations.assert_not_awaited()


@pytest.mark.parametrize("count", [0, 21])
def test_upload_multipart_bounds(upload: UploadHarness, count: int) -> None:
    upload.login()
    response = upload.post(count)
    assert response.status_code == 400, response.text
    upload.no_writes()


@pytest.mark.parametrize("failure", ["validator", "storage"])
def test_upload_real_photo_service_partial_failure(
    upload: UploadHarness, failure: str
) -> None:
    upload.login()
    if failure == "validator":
        upload.validator.validate.side_effect = [
            ClientError("Invalid image format"),
            None,
        ]
    else:
        upload.storage.save.side_effect = [ClientError("Storage unavailable"), None]
    response = upload.post(2)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert len(payload["photos"]) == 1
    assert payload["errors"] == [
        {
            "index": 0,
            "message": "Invalid image format"
            if failure == "validator"
            else "Storage unavailable",
        }
    ]
    assert upload.photos.try_create.await_count == 1
    upload.setter.assert_awaited_once()
