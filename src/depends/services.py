from clients.ya_metrica_service.client import YaMetricaServiceClient
from core.protocols.ya_metrica_service import YaMetricaServiceClientProtocol
from core.services.metrica_tasks_proxy import MetricaTasksProxyService
from typing import Annotated

from fastapi import Cookie, Depends, Header

from clients.callback_service.client import CallbackServiceClient
from core.protocols.callback_service import CallbackServiceClientProtocol
from clients.email_service.client import EmailServiceClient
from clients.notification_service.client import NotificationServiceClient
from clients.seo_service.client import SeoServiceClient
from clients.vk_service.client import VkServiceClient
from clients.yandex_service.client import YandexServiceClient
from core.entities.equestrian import EquestrianContext
from core.exceptions.auth import InvalidCredentials
from core.exceptions.base import ClientError
from core.exceptions.tenant import TenantNotFound
from core.protocols.email_service import EmailServiceClientProtocol
from core.protocols.media import (
    MediaStorageProtocol,
    MediaTypeValidatorProtocol,
    PhotoUrlBuilderProtocol,
)
from core.protocols.notification_service import NotificationServiceClientProtocol
from core.protocols.repositories import (
    BreedGroupRepositoryProtocol,
    BreedRepositoryProtocol,
    CoatColorRepositoryProtocol,
    EquestrianRepositoryProtocol,
    HorseOwnerRepositoryProtocol,
    HorseRepositoryProtocol,
    HorseServiceRelationsRepositoryProtocol,
    HorseServiceRepositoryProtocol,
    NewsRepositoryProtocol,
    PhotoRepositoryProtocol,
    PriceGroupRepositoryProtocol,
    PriceRepositoryProtocol,
    SiteSettingsRepositoryProtocol,
    UserManagementRepositoryProtocol,
    UserRepositoryProtocol,
)
from core.protocols.repositories.horse_repository import HorseChildrenRepositoryProtocol
from core.protocols.security import SecurityProtocol
from core.protocols.seo_service import SeoServiceClientProtocol
from core.protocols.vk_service import VkServiceClientProtocol
from core.protocols.yandex_service import YandexServiceClientProtocol
from core.schemas.users import UserOutDto
from core.services.auth import AuthService
from core.services.breed_groups import BreedGroupService
from core.services.breeds import BreedService
from core.services.callback_request import CallbackRequestService
from core.services.coat_color import CoatColorService
from core.services.email_proxy import EmailProxyService
from core.services.horse import HorseService
from core.services.horse_owner import HorseOwnerService
from core.services.horse_service import HorseServiceService
from core.services.horse_service_relations import HorseServiceRelationsService
from core.services.news import NewsService
from core.services.notification_settings import NotificationSettingsService
from core.services.photos import PhotoService
from core.services.prices import PriceGroupService, PriceService
from core.services.seo_proxy import SeoProxyService
from core.services.site_settings import SiteSettingsService
from core.services.user_management import UserManagementService
from core.services.users import UserService
from core.services.vk_proxy import VkProxyService
from core.services.yandex_proxy import YandexProxyService
from depends.repositories import (
    get_breed_group_repository,
    get_breed_repository,
    get_coat_color_repository,
    get_equestrian_repository,
    get_horse_children_repository,
    get_horse_owner_repository,
    get_horse_repository,
    get_horse_service_relations_repository,
    get_horse_service_repository,
    get_news_repository,
    get_photo_repository,
    get_price_group_repository,
    get_price_repository,
    get_site_settings_repository,
    get_user_management_repository,
    get_user_repository,
)
from depends.utils import (
    get_media_storage,
    get_media_type_validator,
    get_photo_url_builder,
    get_security,
)
from settings import settings


async def get_auth_service(
    user_repository: Annotated[UserRepositoryProtocol, Depends(get_user_repository)],
    security: Annotated[SecurityProtocol, Depends(get_security)],
) -> AuthService:
    return AuthService(user_repository=user_repository, security=security)


async def get_user_service(
    user_repository: Annotated[UserRepositoryProtocol, Depends(get_user_repository)],
    equestrian_repository: Annotated[
        EquestrianRepositoryProtocol, Depends(get_equestrian_repository)
    ],
    security: Annotated[SecurityProtocol, Depends(get_security)],
) -> UserService:
    return UserService(
        repository=user_repository,
        equestrian_repository=equestrian_repository,
        security=security,
    )


async def get_current_user(
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    access_token: Annotated[str | None, Cookie(alias="access_token")] = None,
) -> UserOutDto:
    if access_token is None:
        raise InvalidCredentials("Отсутствуют учетные данные")

    return await auth_service.get_current_user(token=access_token)


async def get_optional_current_user(
    auth_service: Annotated[AuthService, Depends(get_auth_service)],
    access_token: Annotated[str | None, Cookie(alias="access_token")] = None,
) -> UserOutDto | None:
    if access_token is None:
        return None
    return await auth_service.get_current_user(token=access_token)


async def get_email_service_client() -> EmailServiceClientProtocol:
    return EmailServiceClient(base_url=settings.email_service_url)


async def get_email_proxy_service(
    client: Annotated[EmailServiceClientProtocol, Depends(get_email_service_client)],
) -> EmailProxyService:
    return EmailProxyService(client)


async def get_vk_service_client() -> VkServiceClientProtocol:
    return VkServiceClient(base_url=settings.vk_service_url)


async def get_vk_proxy_service(
    client: Annotated[VkServiceClientProtocol, Depends(get_vk_service_client)],
) -> VkProxyService:
    return VkProxyService(client)


async def get_yandex_service_client() -> YandexServiceClientProtocol:
    return YandexServiceClient(base_url=settings.yandex_service_url)


async def get_yandex_proxy_service(
    client: Annotated[YandexServiceClientProtocol, Depends(get_yandex_service_client)],
) -> YandexProxyService:
    return YandexProxyService(client)


async def get_seo_service_client() -> SeoServiceClientProtocol:
    return SeoServiceClient(base_url=settings.seo_service_url)


async def get_seo_proxy_service(
    client: Annotated[SeoServiceClientProtocol, Depends(get_seo_service_client)],
) -> SeoProxyService:
    return SeoProxyService(client)


async def get_notification_service_client() -> NotificationServiceClientProtocol:
    return NotificationServiceClient(base_url=settings.notification_service_url)


async def get_notification_settings_service(
    client: Annotated[
        NotificationServiceClientProtocol, Depends(get_notification_service_client)
    ],
) -> NotificationSettingsService:
    return NotificationSettingsService(client)


async def get_public_equestrian_context(
    equestrian_repository: Annotated[
        EquestrianRepositoryProtocol, Depends(get_equestrian_repository)
    ],
    service_key: Annotated[str | None, Header(alias="X-Equestrian-Service-Key")] = None,
) -> EquestrianContext:
    if service_key is None or not service_key.strip():
        raise ClientError("Отсутствует X-Equestrian-Service-Key")

    equestrian = await equestrian_repository.get_by_service_key(service_key.strip())
    if equestrian is None:
        raise TenantNotFound("Конюшня не найдена")
    return EquestrianContext(id=equestrian.id, source="public")


async def get_public_news_equestrian_context(
    equestrian_repository: Annotated[
        EquestrianRepositoryProtocol, Depends(get_equestrian_repository)
    ],
    service_key: Annotated[str | None, Header(alias="X-Equestrian-Service-Key")] = None,
) -> EquestrianContext:
    if service_key is None or not service_key.strip():
        raise InvalidCredentials("Отсутствует X-Equestrian-Service-Key")
    equestrian = await equestrian_repository.get_by_service_key(service_key.strip())
    if equestrian is None:
        raise InvalidCredentials("Невалидный X-Equestrian-Service-Key")
    return EquestrianContext(id=equestrian.id, source="public")


async def get_protected_equestrian_context(
    current_user: Annotated[UserOutDto, Depends(get_current_user)],
) -> EquestrianContext:
    return EquestrianContext(id=current_user.equestrian_id, source="authenticated")


async def get_read_equestrian_context(
    current_user: Annotated[UserOutDto | None, Depends(get_optional_current_user)],
    equestrian_repository: Annotated[
        EquestrianRepositoryProtocol, Depends(get_equestrian_repository)
    ],
    service_key: Annotated[str | None, Header(alias="X-Equestrian-Service-Key")] = None,
    refresh_token: Annotated[str | None, Cookie(alias="refresh_token")] = None,
) -> EquestrianContext:
    if current_user is not None:
        return EquestrianContext(id=current_user.equestrian_id, source="authenticated")
    if (
        refresh_token is not None
        and refresh_token.strip()
        and (service_key is None or not service_key.strip())
    ):
        raise InvalidCredentials("Отсутствуют учетные данные")
    if service_key is None or not service_key.strip():
        raise InvalidCredentials("Отсутствуют учетные данные")
    equestrian = await equestrian_repository.get_by_service_key(service_key.strip())
    if equestrian is None:
        raise InvalidCredentials("Невалидные учетные данные")
    return EquestrianContext(id=equestrian.id, source="public")


async def get_breed_service(
    breed_repository: Annotated[BreedRepositoryProtocol, Depends(get_breed_repository)],
    breed_group_repository: Annotated[
        BreedGroupRepositoryProtocol, Depends(get_breed_group_repository)
    ],
) -> BreedService:
    return BreedService(
        breed_repository=breed_repository, breed_group_repository=breed_group_repository
    )


async def get_breed_group_service(
    repository: Annotated[
        BreedGroupRepositoryProtocol, Depends(get_breed_group_repository)
    ],
) -> BreedGroupService:
    return BreedGroupService(repository=repository)


async def get_coat_color_service(
    coat_color_repository: Annotated[
        CoatColorRepositoryProtocol, Depends(get_coat_color_repository)
    ],
) -> CoatColorService:
    return CoatColorService(coat_color_repository=coat_color_repository)


async def get_horse_owner_service(
    horse_owner_repository: Annotated[
        HorseOwnerRepositoryProtocol, Depends(get_horse_owner_repository)
    ],
) -> HorseOwnerService:
    return HorseOwnerService(horse_owner_repository=horse_owner_repository)


async def get_horse_service_service(
    horse_service_repository: Annotated[
        HorseServiceRepositoryProtocol, Depends(get_horse_service_repository)
    ],
) -> HorseServiceService:
    return HorseServiceService(horse_service_repository=horse_service_repository)


async def get_horse_service_relations_service(
    relations_repository: Annotated[
        HorseServiceRelationsRepositoryProtocol,
        Depends(get_horse_service_relations_repository),
    ],
    horse_repository: Annotated[HorseRepositoryProtocol, Depends(get_horse_repository)],
    horse_service_repository: Annotated[
        HorseServiceRepositoryProtocol, Depends(get_horse_service_repository)
    ],
) -> HorseServiceRelationsService:
    return HorseServiceRelationsService(
        relations_repository=relations_repository,
        horse_repository=horse_repository,
        horse_service_repository=horse_service_repository,
    )


async def get_photo_service(
    photo_repository: Annotated[PhotoRepositoryProtocol, Depends(get_photo_repository)],
    media_storage: Annotated[MediaStorageProtocol, Depends(get_media_storage)],
    photo_url_builder: Annotated[
        PhotoUrlBuilderProtocol, Depends(get_photo_url_builder)
    ],
    media_type_validator: Annotated[
        MediaTypeValidatorProtocol, Depends(get_media_type_validator)
    ],
) -> PhotoService:
    # Service stays framework-agnostic; adapters are wired via DI.
    return PhotoService(
        photo_repository=photo_repository,
        media_storage=media_storage,
        photo_url_builder=photo_url_builder,
        media_type_validator=media_type_validator,
    )


async def get_site_settings_service(
    site_settings_repository: Annotated[
        SiteSettingsRepositoryProtocol, Depends(get_site_settings_repository)
    ],
) -> SiteSettingsService:
    return SiteSettingsService(site_settings_repository=site_settings_repository)


async def get_price_group_service(
    price_group_repository: Annotated[
        PriceGroupRepositoryProtocol, Depends(get_price_group_repository)
    ],
    price_repository: Annotated[PriceRepositoryProtocol, Depends(get_price_repository)],
) -> PriceGroupService:
    return PriceGroupService(
        price_group_repository=price_group_repository,
        price_repository=price_repository,
    )


async def get_price_service(
    price_repository: Annotated[PriceRepositoryProtocol, Depends(get_price_repository)],
    price_group_repository: Annotated[
        PriceGroupRepositoryProtocol, Depends(get_price_group_repository)
    ],
    photo_repository: Annotated[PhotoRepositoryProtocol, Depends(get_photo_repository)],
    photo_url_builder: Annotated[
        PhotoUrlBuilderProtocol, Depends(get_photo_url_builder)
    ],
    photo_service: Annotated[PhotoService, Depends(get_photo_service)],
) -> PriceService:
    return PriceService(
        price_repository=price_repository,
        price_group_repository=price_group_repository,
        photo_repository=photo_repository,
        photo_url_builder=photo_url_builder,
        photo_service=photo_service,
    )


async def get_horse_service(
    horse_repository: Annotated[HorseRepositoryProtocol, Depends(get_horse_repository)],
    horse_children_repository: Annotated[
        HorseChildrenRepositoryProtocol, Depends(get_horse_children_repository)
    ],
    breed_repository: Annotated[BreedRepositoryProtocol, Depends(get_breed_repository)],
    coat_color_repository: Annotated[
        CoatColorRepositoryProtocol, Depends(get_coat_color_repository)
    ],
    horse_owner_repository: Annotated[
        HorseOwnerRepositoryProtocol, Depends(get_horse_owner_repository)
    ],
    photo_repository: Annotated[PhotoRepositoryProtocol, Depends(get_photo_repository)],
    photo_url_builder: Annotated[
        PhotoUrlBuilderProtocol, Depends(get_photo_url_builder)
    ],
    photo_service: Annotated[PhotoService, Depends(get_photo_service)],
) -> HorseService:
    return HorseService(
        horse_repository=horse_repository,
        horse_children_repository=horse_children_repository,
        breed_repository=breed_repository,
        coat_color_repository=coat_color_repository,
        horse_owner_repository=horse_owner_repository,
        photo_repository=photo_repository,
        photo_url_builder=photo_url_builder,
        photo_service=photo_service,
    )


async def get_news_service(
    news_repository: Annotated[NewsRepositoryProtocol, Depends(get_news_repository)],
    photo_repository: Annotated[PhotoRepositoryProtocol, Depends(get_photo_repository)],
    photo_url_builder: Annotated[
        PhotoUrlBuilderProtocol, Depends(get_photo_url_builder)
    ],
    photo_service: Annotated[PhotoService, Depends(get_photo_service)],
) -> NewsService:
    return NewsService(
        news_repository=news_repository,
        photo_repository=photo_repository,
        photo_url_builder=photo_url_builder,
        photo_service=photo_service,
    )


async def get_service_context(
    service_key: Annotated[str | None, Header(alias="X-Service-Key")] = None,
) -> None:
    """Validate X-Service-Key header for service endpoints."""
    from settings import settings

    if not settings.service_key:
        raise ClientError("Сервисные эндпоинты недоступны: SERVICE_KEY не настроен")

    if service_key is None or service_key.strip() != settings.service_key:
        from core.exceptions.auth import InvalidServiceKey

        raise InvalidServiceKey()


async def get_service_pagination_params(
    limit: int = 100,
    offset: int = 0,
) -> dict:
    """Validate pagination parameters for service endpoints."""
    if limit < 1:
        raise ClientError("limit должен быть положительным числом")
    if limit > 5000:
        raise ClientError("limit не может превышать 5000")
    if offset < 0:
        raise ClientError("offset не может быть отрицательным")

    return {"limit": limit, "offset": offset}


async def get_user_management_service(
    user_management_repository: Annotated[
        UserManagementRepositoryProtocol, Depends(get_user_management_repository)
    ],
    security: Annotated[SecurityProtocol, Depends(get_security)],
) -> UserManagementService:
    return UserManagementService(
        repository=user_management_repository,
        security=security,
    )


async def get_callback_service_client() -> CallbackServiceClientProtocol:
    return CallbackServiceClient(
        base_url=settings.callback_service_url,
        service_key=settings.callback_peer_service_key.get_secret_value(),
        timeout=settings.callback_peer_timeout,
        production=settings.environment.lower() == "production",
    )


async def get_callback_request_service(
    client: Annotated[
        CallbackServiceClientProtocol, Depends(get_callback_service_client)
    ],
) -> CallbackRequestService:
    return CallbackRequestService(client)


async def get_ya_metrica_service_client() -> YaMetricaServiceClientProtocol:
    return YaMetricaServiceClient(base_url=settings.ya_metrica_service_url)


async def get_metrica_tasks_proxy_service(
    client: Annotated[
        YaMetricaServiceClientProtocol, Depends(get_ya_metrica_service_client)
    ],
) -> MetricaTasksProxyService:
    return MetricaTasksProxyService(client)
