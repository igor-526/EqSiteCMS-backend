from typing import Protocol
from uuid import UUID

from core.schemas import CallbackRequestedData


class CallbackPublishUnavailable(Exception):
    """No input, transport URL or underlying exception diagnostics."""


class CallbackRequestEventPublisherProtocol(Protocol):
    async def publish(
        self, *, payload: CallbackRequestedData, event_id: UUID | None = None
    ) -> UUID: ...
