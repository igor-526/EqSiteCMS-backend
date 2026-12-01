from hmac import compare_digest

from fastapi import HTTPException, Request

from settings import settings
from utils.callback_ip import contains, networks, resolve_peer


def guard_callback_notify(request: Request) -> None:
    try:
        allowed = networks(settings.callback_notify_allowed_cidrs)
        trusted = networks(settings.trusted_proxy_cidrs)
        peer = resolve_peer(request, trusted)
        if not contains(peer, allowed):
            raise ValueError
    except ValueError:
        raise HTTPException(status_code=403, detail="Callback peer denied") from None
    expected = settings.callback_notify_service_key.get_secret_value()
    keys = request.headers.getlist("x-service-key")
    if (
        not expected
        or len(keys) != 1
        or not compare_digest(keys[0].encode("utf-8"), expected.encode("utf-8"))
    ):
        raise HTTPException(status_code=401, detail="Invalid callback service key")
