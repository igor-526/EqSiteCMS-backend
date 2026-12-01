import logging
from uuid import UUID, uuid4

from nats.js.api import PubAck

from clients.nats.client import NatsJetstreamClient
from core.schemas import CallbackRequestedData, MessagingBaseEventData, MessagingEvent
from settings import NatsSettings


logger = logging.getLogger(__name__)


class NatsEventPublisher:
    def __init__(
        self,
        *,
        client: NatsJetstreamClient,
        settings: NatsSettings,
    ) -> None:
        self._client = client
        self._settings = settings

    async def _publish_event(
        self,
        *,
        event: MessagingEvent,
        payload: MessagingBaseEventData,
        headers: dict[str, str] | None = None,
    ) -> PubAck:
        completed_headers = {
            "Nats-Msg-Id": str(event.event_id),
        }
        if headers is not None:
            completed_headers.update(headers)
        return await self._client.publish(
            subject=event.event_subject,
            payload=payload.model_dump_json().encode("utf-8"),
            headers=completed_headers,
        )


class CallbackRequestEventPublisher(NatsEventPublisher):
    def __init__(
        self,
        *,
        client: NatsJetstreamClient,
        settings: NatsSettings,
    ) -> None:
        super().__init__(
            client=client,
            settings=settings,
        )

    async def publish(
        self, *, payload: CallbackRequestedData, event_id: UUID | None = None
    ) -> UUID:
        event = MessagingEvent(
            event_subject=self._settings.nats_subject_callback_requested,
            event_id=event_id if event_id is not None else uuid4(),
        )
        ack = await self._publish_event(
            event=event,
            payload=payload,
        )
        if (
            not isinstance(ack, PubAck)
            or ack.stream != self._settings.nats_stream_site_events
            or ack.seq <= 0
        ):
            raise RuntimeError("Callback publish not acknowledged")
        if ack.duplicate:
            logger.warning("CALLBACK_PUBLISH_DUPLICATE event_id=%s", event.event_id)
        return event.event_id
