import asyncio

from core.protocols.publishers import CallbackRequestEventPublisherProtocol
from core.protocols.publishers.callback_request_event_publisher import (
    CallbackPublishUnavailable,
)
from core.schemas import CallbackRequestedData
from core.schemas.callback_notify import CallbackNotifyAcceptedDto, CallbackNotifyInDto


class CallbackNotifyService:
    def __init__(self, publisher: CallbackRequestEventPublisherProtocol) -> None:
        self._publisher = publisher

    async def notify(self, data: CallbackNotifyInDto) -> CallbackNotifyAcceptedDto:
        payload = CallbackRequestedData.model_validate(
            data.model_dump(exclude={"event_id"})
        )
        try:
            async with asyncio.timeout(3):
                await self._publisher.publish(payload=payload, event_id=data.event_id)
        except Exception:
            # No exception/input/URL diagnostics, no persistence or local retry.
            raise CallbackPublishUnavailable("CALLBACK_PUBLISH_UNAVAILABLE") from None
        return CallbackNotifyAcceptedDto(event_id=data.event_id)
