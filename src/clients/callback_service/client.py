import asyncio
import logging
from uuid import UUID

import httpx
from pydantic import TypeAdapter, ValidationError

from core.protocols.callback_service import CallbackPeerError
from core.protocols.callback_privacy import callback_sensitive as _peer_active
from core.schemas.callbackrequest import (
    CallbackRequestOutDto,
    CallbackRequestPageOutDto,
    CallbackRequestQueryDto,
    CallbackRequestStatusOutDto,
)


class _PeerLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return not _peer_active.get()


# HTTP libraries may log the query/headers at INFO/DEBUG. Scope suppression to
# this hop; do not silence unrelated routes/clients, including concurrent tasks.
for _name in (
    "httpx",
    "httpcore.connection",
    "httpcore.http11",
    "httpcore.http2",
    "httpcore.proxy",
    "httpcore.socks",
):
    logging.getLogger(_name).addFilter(_PeerLogFilter())


class CallbackServiceClient:
    def __init__(
        self,
        *,
        base_url: str,
        service_key: str,
        timeout: float = 4.0,
        production: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._key = service_key
        self._timeout = timeout
        self._transport = transport
        self._missing = not base_url.strip() or not service_key.strip()
        self._ready = False
        try:
            url = httpx.URL(base_url)
            self._ready = (
                bool(url.host)
                and url.scheme in ({"https"} if production else {"http", "https"})
                and not url.username
                and not url.password
                and not url.query
                and not url.fragment
                and url.path in {"", "/"}
                and bool(service_key.strip())
                and service_key == service_key.strip()
                and 0 < timeout <= 4
            )
        except (httpx.InvalidURL, ValueError):
            pass

    async def _request[T](
        self,
        method: str,
        path: str,
        adapter: TypeAdapter[T],
        *,
        equestrian_id: UUID | None = None,
        params: list[tuple[str, str]] | None = None,
        body: dict[str, int | bool] | None = None,
        domain_errors: bool = False,
    ) -> T:
        if not self._ready:
            raise CallbackPeerError(503 if self._missing else 502)
        headers = {"X-Service-Key": self._key, "Accept": "application/json"}
        if equestrian_id is not None:
            headers["X-Equestrian-Id"] = str(equestrian_id)
        token = _peer_active.set(True)
        try:
            # One attempt, including connection/pool/response; no mutation retry.
            async with asyncio.timeout(10):
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(self._timeout),
                    trust_env=False,
                    follow_redirects=False,
                    verify=True,
                    transport=self._transport,
                ) as client:
                    response = await client.request(
                        method,
                        self._base_url + path,
                        headers=headers,
                        params=httpx.QueryParams(tuple(params))
                        if params is not None
                        else None,
                        json=body,
                    )
                if response.status_code != 200:
                    allowed = {400, 404, 422} if domain_errors else set()
                    if equestrian_id is not None:
                        allowed.add(401)  # missing/unknown/disabled actor tenant
                    allowed.add(503)  # RF SQLite busy exhaustion
                    raise CallbackPeerError(
                        response.status_code if response.status_code in allowed else 502
                    )
                result = adapter.validate_json(response.content, strict=True)
                contacts = (
                    result.items
                    if isinstance(result, CallbackRequestPageOutDto)
                    else [result]
                    if isinstance(result, CallbackRequestOutDto)
                    else []
                )
                for contact in contacts:
                    if (
                        not set(CallbackRequestOutDto.model_fields)
                        <= contact.model_fields_set
                    ):
                        raise CallbackPeerError()
                    if contact.created_at.tzinfo is None:
                        raise CallbackPeerError()
                return result
        except CallbackPeerError:
            raise
        except (httpx.HTTPError, ValidationError, ValueError, TimeoutError):
            # No URL/body/cause in the outward exception. No DB fallback.
            raise CallbackPeerError() from None
        finally:
            _peer_active.reset(token)

    async def statuses(self) -> list[CallbackRequestStatusOutDto]:
        return await self._request(
            "GET",
            "/api/callback_requests/statuses",
            TypeAdapter(list[CallbackRequestStatusOutDto]),
        )

    async def list_page(
        self, *, equestrian_id: UUID, query: CallbackRequestQueryDto
    ) -> CallbackRequestPageOutDto:
        params: list[tuple[str, str]] = []
        for field, alias in (("statuses", "status"), ("spam", "is_spam")):
            values = getattr(query, field)
            if values is not None:
                params.extend((alias, str(v).lower()) for v in values)
        for field, alias in (
            ("created_from", "created_at_from"),
            ("created_to", "created_at_to"),
        ):
            value = getattr(query, field)
            if value is not None:
                params.append((alias, value.isoformat()))
        for field in (
            "name",
            "phone",
            "comment",
            "sort_by",
            "direction",
            "limit",
            "offset",
        ):
            value = getattr(query, field)
            if value is not None:
                params.append((field, str(value)))
        return await self._request(
            "GET",
            "/api/callback_requests",
            TypeAdapter(CallbackRequestPageOutDto),
            equestrian_id=equestrian_id,
            params=params,
            domain_errors=True,
        )

    async def detail(self, *, id: UUID, equestrian_id: UUID) -> CallbackRequestOutDto:
        result = await self._request(
            "GET",
            f"/api/callback_requests/{id}",
            TypeAdapter(CallbackRequestOutDto),
            equestrian_id=equestrian_id,
            domain_errors=True,
        )
        if result.id != id:
            raise CallbackPeerError()
        return result

    async def _mutate(
        self,
        *,
        id: UUID,
        action: str,
        body: dict[str, int | bool],
        equestrian_id: UUID | None,
    ) -> CallbackRequestOutDto:
        prefix = (
            "/api/callback_requests"
            if equestrian_id is not None
            else "/api/service/callback_requests"
        )
        result = await self._request(
            "PATCH",
            f"{prefix}/{id}/{action}",
            TypeAdapter(CallbackRequestOutDto),
            equestrian_id=equestrian_id,
            body=body,
            domain_errors=True,
        )
        if result.id != id:
            raise CallbackPeerError()
        return result

    async def set_status(
        self, *, id: UUID, status: int, equestrian_id: UUID | None
    ) -> CallbackRequestOutDto:
        return await self._mutate(
            id=id, action="status", body={"status": status}, equestrian_id=equestrian_id
        )

    async def set_spam(
        self, *, id: UUID, is_spam: bool, equestrian_id: UUID | None
    ) -> CallbackRequestOutDto:
        return await self._mutate(
            id=id, action="spam", body={"is_spam": is_spam}, equestrian_id=equestrian_id
        )

    async def confirm_delivery(self, *, id: UUID) -> CallbackRequestOutDto:
        return await self._mutate(
            id=id,
            action="notifications-delivered",
            body={"notifications_delivered": True},
            equestrian_id=None,
        )
