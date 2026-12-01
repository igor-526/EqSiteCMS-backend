import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.logging import ignore_logger
from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration
from sentry_sdk.types import Event
from typing import Any, cast

from settings import SentrySettings, sentry_settings
from core.protocols.callback_privacy import callback_sensitive, is_callback_url

_SENSITIVE_KEYS = {
    "authorization",
    "cookie",
    "cookies",
    "service_key",
    "service-key",
    "x-service-key",
    "password",
    "postgres_password",
    "smtp_password",
    "dsn",
}


def _sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: "[Filtered]"
            if str(key).lower().replace("-", "_")
            in {item.replace("-", "_") for item in _SENSITIVE_KEYS}
            else _sanitize(item)
            for key, item in value.items()
            if str(key).lower() not in {"data", "body"}
        }
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    return value


def _callback_event(event: Event) -> bool:
    request = event.get("request") or {}
    return (
        callback_sensitive.get()
        or (isinstance(request, dict) and is_callback_url(request.get("url")))
        or is_callback_url(event.get("transaction"))
    )


def before_send(event: Event, _: dict[str, Any]) -> Event | None:
    if _callback_event(event):
        return None
    return cast(Event, _sanitize(event))


def before_send_transaction(event: Event, _: dict[str, Any]) -> Event | None:
    return None if _callback_event(event) else event


def before_breadcrumb(crumb: Any, _: dict[str, Any]) -> Any:
    data = crumb.get("data") or {}
    if callback_sensitive.get() or is_callback_url(data.get("url")):
        return None
    return crumb


def configure_sentry(config: SentrySettings = sentry_settings) -> None:
    if not config.sentry_enabled:
        return

    sentry_sdk.init(
        dsn=config.sentry_dsn,
        environment=config.sentry_environment,
        release=config.sentry_release,
        traces_sample_rate=config.sentry_traces_sample_rate,
        send_default_pii=False,
        max_request_body_size="never",
        before_send=before_send,
        before_send_transaction=before_send_transaction,
        before_breadcrumb=before_breadcrumb,
        integrations=[FastApiIntegration(), SqlalchemyIntegration()],
    )

    # Транзиентные reconnect'ы NATS не являются инцидентами: собственный
    # error_cb клиента эскалирует их сам, а логирование библиотеки
    # не должно обходить эту политику.
    ignore_logger("nats.aio.client")
