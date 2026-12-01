import re
from datetime import datetime
from uuid import UUID

from core.exceptions.auth import InvalidCredentials
from core.exceptions.base import ClientError, UnprocessableEntityError
from core.protocols.callback_service import CallbackServiceClientProtocol
from core.schemas.callbackrequest import (
    CallbackRequestOutDto,
    CallbackRequestPageOutDto,
    CallbackRequestQueryDto,
    CallbackRequestStatusOutDto,
)
from core.schemas.users import UserOutDto

ALLOWED_ADMIN_ROLES = {"ADMIN", "SUPERUSER"}
MAX_REGEX_LENGTH = 128


def _require_admin(user: UserOutDto) -> None:
    if not {scope.scope_name for scope in user.scopes}.intersection(
        ALLOWED_ADMIN_ROLES
    ):
        from core.exceptions.auth import ForbiddenError

        raise ForbiddenError("Недостаточно прав")
    if not isinstance(user.equestrian_id, UUID):
        raise InvalidCredentials()


def _safe_pattern(value: str | None, *, phone: bool = False) -> str | None:
    if value is None or not value.strip():
        return None
    pattern = value.strip()
    if len(pattern) > MAX_REGEX_LENGTH:
        raise UnprocessableEntityError("Регулярное выражение слишком длинное")
    if phone and re.search(r"[A-Za-zА-Яа-яЁё]", pattern):
        raise UnprocessableEntityError("Фильтр телефона не может содержать буквы")
    if re.search(r"\(\?[=!<]|\\[1-9]|\{\d{4,}", pattern) or re.search(
        r"\((?:[^()]|\\.)*[*+](?:[^()]|\\.)*\)\s*(?:[*+]|\{)", pattern
    ):
        raise UnprocessableEntityError("Опасное регулярное выражение")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise UnprocessableEntityError("Невалидное регулярное выражение") from exc
    return pattern


class CallbackRequestService:
    def __init__(self, client: CallbackServiceClientProtocol) -> None:
        self.client = client

    async def statuses(self) -> list[CallbackRequestStatusOutDto]:
        return await self.client.statuses()

    async def list(
        self,
        *,
        user: UserOutDto,
        statuses: list[int] | None,
        spam: list[bool] | None,
        created_from: datetime | None,
        created_to: datetime | None,
        name: str | None,
        phone: str | None,
        comment: str | None,
        sort_by: str,
        direction: str,
        limit: int,
        offset: int,
    ) -> CallbackRequestPageOutDto:
        _require_admin(user)
        if created_from and created_to and created_from > created_to:
            raise ClientError("Некорректный диапазон дат")
        query = CallbackRequestQueryDto(
            statuses=statuses,
            spam=spam,
            created_from=created_from,
            created_to=created_to,
            name=_safe_pattern(name),
            phone=_safe_pattern(phone, phone=True),
            comment=_safe_pattern(comment),
            sort_by=sort_by,
            direction=direction,
            limit=limit,
            offset=offset,
        )
        return await self.client.list_page(
            equestrian_id=user.equestrian_id, query=query
        )

    async def detail(self, *, id: UUID, user: UserOutDto) -> CallbackRequestOutDto:
        _require_admin(user)
        return await self.client.detail(id=id, equestrian_id=user.equestrian_id)

    async def set_status(
        self, *, id: UUID, status: int, user: UserOutDto | None = None
    ) -> CallbackRequestOutDto:
        if user is not None:
            _require_admin(user)
        return await self.client.set_status(
            id=id,
            status=status,
            equestrian_id=None if user is None else user.equestrian_id,
        )

    async def set_spam(
        self, *, id: UUID, is_spam: bool, user: UserOutDto | None = None
    ) -> CallbackRequestOutDto:
        if user is not None:
            _require_admin(user)
        return await self.client.set_spam(
            id=id,
            is_spam=is_spam,
            equestrian_id=None if user is None else user.equestrian_id,
        )

    async def confirm_delivery(
        self, *, id: UUID, delivered: bool
    ) -> CallbackRequestOutDto:
        if delivered is not True:
            raise ClientError("Подтверждение доставки может быть только true")
        return await self.client.confirm_delivery(id=id)
