from contextvars import ContextVar
from urllib.parse import urlsplit

callback_sensitive: ContextVar[bool] = ContextVar("callback_sensitive", default=False)
CALLBACK_PREFIXES = ("/api/callback_requests", "/api/service/callback_requests")


def is_callback_path(path: str) -> bool:
    return any(
        path == prefix or path.startswith(prefix + "/") for prefix in CALLBACK_PREFIXES
    )


def is_callback_url(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        # Sentry transaction names may carry an HTTP method before the path.
        return is_callback_path(urlsplit(value.split(" ", 1)[-1]).path)
    except ValueError:
        return False
