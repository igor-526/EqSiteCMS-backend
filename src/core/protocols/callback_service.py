from typing import Protocol
from uuid import UUID

from core.schemas.callbackrequest import (
    CallbackRequestOutDto,
    CallbackRequestPageOutDto,
    CallbackRequestQueryDto,
    CallbackRequestStatusOutDto,
)


class CallbackPeerError(Exception):
    """Only an allowlisted status; never peer input, URL or response diagnostics."""

    def __init__(self, status_code: int = 502) -> None:
        self.status_code = (
            status_code if status_code in {400, 401, 404, 422, 503} else 502
        )
        super().__init__(
            "CALLBACK_PEER_UNAVAILABLE"
            if self.status_code in {502, 503}
            else "CALLBACK_REQUEST_REJECTED"
        )


class CallbackServiceClientProtocol(Protocol):
    async def statuses(self) -> list[CallbackRequestStatusOutDto]: ...

    async def list_page(
        self, *, equestrian_id: UUID, query: CallbackRequestQueryDto
    ) -> CallbackRequestPageOutDto: ...

    async def detail(
        self, *, id: UUID, equestrian_id: UUID
    ) -> CallbackRequestOutDto: ...

    async def set_status(
        self, *, id: UUID, status: int, equestrian_id: UUID | None
    ) -> CallbackRequestOutDto: ...

    async def set_spam(
        self, *, id: UUID, is_spam: bool, equestrian_id: UUID | None
    ) -> CallbackRequestOutDto: ...

    async def confirm_delivery(self, *, id: UUID) -> CallbackRequestOutDto: ...
