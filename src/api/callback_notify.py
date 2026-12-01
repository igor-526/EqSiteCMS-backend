from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.routing import APIRoute

from core.schemas.callback_notify import CallbackNotifyAcceptedDto, CallbackNotifyInDto
from core.services.callback_notify import CallbackNotifyService
from depends.callback_notify import guard_callback_notify
from depends.publishers import get_callback_request_event_publisher
from core.protocols.publishers import CallbackRequestEventPublisherProtocol
from core.protocols.publishers.callback_request_event_publisher import (
    CallbackPublishUnavailable,
)


class CallbackNotifyRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            # FastAPI normally reads JSON before Depends. This boundary must not.
            guard_callback_notify(request)
            return await original(request)

        return guarded


router = APIRouter(route_class=CallbackNotifyRoute)


def get_callback_notify_service(
    publisher: Annotated[
        CallbackRequestEventPublisherProtocol,
        Depends(get_callback_request_event_publisher),
    ],
) -> CallbackNotifyService:
    return CallbackNotifyService(publisher)


@router.post(
    "/notify",
    status_code=202,
    response_model=CallbackNotifyAcceptedDto,
    responses={
        401: {"description": "Missing/invalid dedicated service key"},
        403: {"description": "Source peer denied before key/body"},
        503: {"description": "Publication not confirmed"},
    },
    openapi_extra={
        "parameters": [
            {
                "name": "X-Service-Key",
                "in": "header",
                "required": True,
                "schema": {"type": "string"},
                "description": "Dedicated RF to backend notify credential; not CMS auth",
            }
        ],
    },
)
async def notify_callback_request(
    data: CallbackNotifyInDto,
    service: Annotated[CallbackNotifyService, Depends(get_callback_notify_service)],
) -> CallbackNotifyAcceptedDto:
    try:
        return await service.notify(data)
    except CallbackPublishUnavailable:
        raise HTTPException(
            status_code=503, detail="Callback publish unavailable"
        ) from None
