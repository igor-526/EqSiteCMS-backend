from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI
from fastapi.routing import APIRoute


@dataclass(frozen=True)
class AccessRule:
    access_class: str
    roles: str
    tenant_selector: str
    owner_rule: str
    without_auth: str
    with_auth: str
    foreign: str
    validation: str
    tests: str


PUBLIC_POSTS = {
    ("POST", "/api/auth/register"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/refresh"),
    ("POST", "/api/callback_requests"),
    ("POST", "/api/emails/send-confirmation"),
    ("PATCH", "/api/emails/confirm"),
}
PROTECTED_GET_PREFIXES = (
    "/api/auth/me",
    "/api/news-cms",
    "/api/users/me",
    "/api/user-management/",
    "/api/emails/me",
    "/api/notification-settings",
)
EMAIL_OWNER = {
    ("POST", "/api/emails"),
    ("PATCH", "/api/emails"),
    ("DELETE", "/api/emails/{user_id}"),
}
SERVICE_ROUTES = {("GET", "/api/service/users/")}
SERVICE_ROUTES.update(
    {
        ("PATCH", "/api/service/callback_requests/{id}/status"),
        ("PATCH", "/api/service/callback_requests/{id}/spam"),
        ("PATCH", "/api/service/callback_requests/{id}/notifications-delivered"),
    }
)
NOTIFICATION_SETTINGS_WRITE = {
    ("PATCH", "/api/notification-settings/{event_code}/{channel_code}")
}
VK_OWNER_WRITE = {
    ("POST", "/api/vks/issue-confirmation"),
    ("DELETE", "/api/vks/{user_id}"),
}


def classify(method: str, path: str) -> AccessRule:
    key = (method, path)
    tests = "tests/unit/api; tests/unit/depends/test_auth_dependencies.py"
    if key == ("POST", "/api/service/callback_requests/notify"):
        return AccessRule(
            "protected IP service write",
            "callback peer; not CMS roles",
            "none; dedicated X-Service-Key",
            "source IP before key before DTO",
            "403 foreign IP; 401 missing key",
            "202 after PubAck; 401 invalid key",
            "403 foreign IP before body",
            "422 closed DTO; 503 unconfirmed publish",
            "tests/unit/api/test_callback_notify.py",
        )
    if path == "/health":
        return AccessRule(
            "public health",
            "all",
            "N/A",
            "N/A",
            "200",
            "200",
            "N/A",
            "N/A",
            "tests/unit/api/test_route_order.py",
        )
    if path.startswith("/api/seo/"):
        success = "201" if method == "POST" else "204" if method == "DELETE" else "200"
        if path == "/api/seo/metrica/tasks":
            return AccessRule(
                "protected GET exception",
                "SEO only; no ADMIN/SUPERUSER/DEVELOPER override",
                "actor cookie; equestrian_id from session; client selector ignored",
                "tenant scoped; private task history is not public read",
                "401",
                "200; without SEO 403 before downstream; 401/403 before query",
                "foreign tenant not addressable",
                "400 invalid limit/offset before peer; 502 unavailable/invalid downstream",
                "tests/unit/api/test_metrica_tasks_proxy.py; tests/unit/api/test_metrica_tasks_client.py",
            )
        if path == "/api/seo/parse-jobs":
            return AccessRule(
                "protected write",
                "SEO only; no ADMIN/SUPERUSER/DEVELOPER override",
                "actor cookie; equestrian_id from session; client selector ignored",
                "tenant scoped; internal SEO administration data is not public read",
                "401",
                "202; without SEO 403 before downstream; 401/403 before body",
                "foreign tenant not addressable; body equestrian_id forbidden",
                "400 malformed body/provider or missing binding; 502 unavailable/invalid downstream; 503 queue unavailable",
                "tests/unit/api/test_seo_proxy_api.py",
            )
        seo_validation = []
        if path in {"/api/seo/search-queries", "/api/seo/pages"}:
            seo_validation.append(
                "400 nonnumeric limit/offset or unknown ordering; limit/offset clamped"
            )
        if path in {"/api/seo/pages", "/api/seo/search-queries"}:
            seo_validation.append(
                "400 unknown mode/metric, malformed date, unpaired dates or date_from > date_to before downstream"
            )
        if path == "/api/seo/search-queries":
            seo_validation.append(
                "ordering syntax checked before downstream; 502 invalid metrics_table; unknown v1 fields retained"
            )
        if "{item_id}" in path:
            seo_validation.append("400 malformed item_id; 404 foreign/missing item")
        if method in {"POST", "PATCH"}:
            seo_validation.append("400 malformed body/value; 409 duplicate")
        seo_validation.append("502 unavailable downstream")
        return AccessRule(
            "protected GET exception" if method == "GET" else "protected write",
            "SEO only; no ADMIN/SUPERUSER/DEVELOPER override",
            "actor cookie; equestrian_id from session; client selector ignored",
            "tenant scoped; internal SEO administration data is not public read",
            "401",
            success
            + "; without SEO 403 before downstream; "
            + "; ".join(seo_validation),
            (
                "404 foreign/missing item"
                if "{item_id}" in path
                else "foreign tenant not addressable"
            ),
            "; ".join(seo_validation),
            "tests/unit/api/test_seo_proxy_api.py",
        )
    if path.startswith("/api/yandex/"):
        outcomes = {
            ("GET", "/api/yandex/auth/link"): (
                "200",
                "not addressable",
                "N/A",
            ),
            ("POST", "/api/yandex/auth/code"): (
                "200",
                "403 state mismatch (including non-UUID)",
                "400 missing/blank code/state or malformed body",
            ),
            ("GET", "/api/yandex/accounts"): (
                "200",
                "tenant-scoped list; foreign tenant not addressable",
                "400 nonnumeric limit/offset; limit/offset clamped",
            ),
            ("DELETE", "/api/yandex/accounts/{account_id}"): (
                "204",
                "404 foreign/missing account before target downstream",
                "400 malformed account_id",
            ),
            ("GET", "/api/yandex/metrica/counters"): (
                "200",
                "404 foreign/missing account before target downstream",
                "400 missing/malformed account_id or nonnumeric limit/offset; limit/offset clamped",
            ),
            ("GET", "/api/yandex/metrica/connection"): (
                "200 counter or null",
                "connection not addressable",
                "N/A",
            ),
            ("POST", "/api/yandex/metrica/connection"): (
                "200",
                "404 foreign/missing account before target downstream",
                "400 missing/malformed body/account UUID; counter_id must be 1..31 ASCII digits (number coerced to string)",
            ),
            ("DELETE", "/api/yandex/metrica/connection"): (
                "204 idempotent",
                "connection not addressable",
                "N/A",
            ),
        }
        success, foreign, validation = outcomes[key]
        return AccessRule(
            "protected GET exception" if method == "GET" else "protected write",
            "SEO only; no ADMIN/SUPERUSER/DEVELOPER override",
            "actor cookie; equestrian_id from session",
            "tenant scoped; PII/OAuth data is not public read",
            "401",
            success + "; without SEO 403 before downstream",
            foreign,
            (validation + "; " if validation != "N/A" else "")
            + "peer 400; 502 unavailable downstream",
            "tests/unit/api/test_yandex_proxy_api.py",
        )
    if key == ("GET", "/api/callback_requests/statuses"):
        return AccessRule(
            "public read",
            "all",
            "N/A",
            "N/A",
            "200",
            "200",
            "N/A",
            "N/A",
            "tests/unit/api/test_callback_requests_api.py",
        )
    if method == "GET" and path.startswith("/api/callback_requests"):
        return AccessRule(
            "protected GET exception",
            "ADMIN or SUPERUSER",
            "actor cookie",
            "tenant scoped",
            "401",
            "200; other role 403",
            "404/non-disclosing",
            "422 malformed",
            "tests/unit/api/test_callback_requests_api.py",
        )
    if key in SERVICE_ROUTES:
        return AccessRule(
            "service API",
            "microservice",
            "N/A",
            "N/A",
            "401",
            "200 with X-Service-Key",
            "401",
            "422 structural; delivery false 422"
            if "callback_requests" in path
            else "400 malformed",
            "tests/unit/api/test_callback_requests_api.py"
            if "callback_requests" in path
            else "tests/unit/api/test_service_users_api.py",
        )
    if key == ("POST", "/api/callback_requests"):
        return AccessRule(
            "disabled legacy public write",
            "all",
            "not evaluated",
            "no intake/storage",
            "410 before body",
            "410 before body",
            "N/A",
            "body not parsed; no redirect/fallback",
            "tests/unit/api/test_callback_requests_api.py",
        )
    if key in EMAIL_OWNER:
        success = "201" if method == "POST" else ("200" if method == "PATCH" else "204")
        return AccessRule(
            "protected owner write",
            "owner only",
            "actor cookie",
            "target user_id == actor.id; no role override",
            "401",
            success,
            "403 before lookup/downstream",
            "400 malformed/invalid; 404 missing; 409 different create",
            "tests/unit/api/test_email_proxy_api.py",
        )
    if key in NOTIFICATION_SETTINGS_WRITE:
        return AccessRule(
            "protected owner write",
            "ADMIN or SUPERUSER",
            "actor cookie",
            "owner derived from actor; no user_id input",
            "401",
            "200",
            "not addressable; 403 ineligible",
            "400 malformed; 404 unknown/inactive combination",
            "tests/unit/api/test_notification_ui_gateway.py",
        )
    if key in VK_OWNER_WRITE:
        return AccessRule(
            "protected owner write",
            "owner only",
            "actor cookie",
            "owner derived from actor; no role override",
            "401",
            "201" if method == "POST" else "204",
            "403 before lookup/downstream",
            "400 malformed; 409 active/blocked binding",
            "tests/unit/api/test_vk_proxy_api.py",
        )
    if key == ("GET", "/api/vks/bot-info"):
        return AccessRule(
            "public read",
            "all",
            "N/A",
            "N/A",
            "200; 503 while the VK group is unconfigured",
            "same contract",
            "N/A",
            "502 unavailable downstream",
            "tests/unit/api/test_vk_proxy_api.py",
        )
    if key == ("GET", "/api/vks/me"):
        return AccessRule(
            "protected GET exception",
            "authenticated owner",
            "actor cookie",
            "owner derived from actor; binding state is not public read",
            "401",
            "200 or 404",
            "not addressable",
            "502 malformed/unavailable downstream",
            "tests/unit/api/test_vk_proxy_api.py",
        )
    if key == ("GET", "/api/emails/me"):
        return AccessRule(
            "protected GET exception",
            "authenticated owner",
            "actor cookie",
            "owner derived from actor; PII is not public read",
            "401",
            "200 or 404",
            "not addressable",
            "502 malformed/unavailable downstream",
            "tests/unit/api/test_notification_ui_gateway.py",
        )
    if key == ("GET", "/api/notification-settings"):
        return AccessRule(
            "protected GET exception",
            "authenticated; catalog filtered by actor scopes",
            "actor cookie",
            "owner derived from actor; preferences are not public read",
            "401",
            "200, including empty catalog",
            "not addressable",
            "502 malformed/unavailable downstream",
            "tests/unit/api/test_notification_ui_gateway.py",
        )
    if key == ("POST", "/api/auth/refresh"):
        return AccessRule(
            "public auth exception",
            "refresh-cookie holder",
            "N/A",
            "self",
            "401 without refresh cookie",
            "200 with valid refresh cookie",
            "N/A",
            "400 malformed",
            tests,
        )
    if key in PUBLIC_POSTS:
        validation = (
            "400 malformed/invalid"
            if path.startswith("/api/emails/")
            else "400/422 by endpoint contract"
        )
        return AccessRule(
            "public write exception",
            "all",
            "body/host as applicable",
            "N/A",
            "success/domain status without access cookie",
            "same contract",
            "N/A",
            validation,
            tests,
        )
    if method == "GET" and path in {
        "/api/news",
        "/api/news/by-slug/{slug}",
        "/api/news/{news_id}",
    }:
        return AccessRule(
            "public read",
            "all",
            "X-Equestrian-Service-Key (required even with cookie)",
            "tenant scoped; published and not deleted",
            "200/404; missing/invalid selector 401",
            "same public contract; no privileged bypass",
            "404 detail; excluded from list",
            "422 structural",
            "tests/unit/api/test_news_access.py",
        )
    if path == "/api/news-cms" or (
        method in {"POST", "PATCH", "DELETE"}
        and path in {"/api/news", "/api/news/{news_id}"}
    ):
        success = {"GET": "200", "POST": "201", "PATCH": "200", "DELETE": "204"}[method]
        return AccessRule(
            "protected GET exception" if method == "GET" else "protected write",
            "SUPERUSER or ADMIN or DEVELOPER",
            "CMS cookie tenant",
            "tenant scoped",
            "401",
            success + "; no scope 403; invalid context 401",
            "400 missing/foreign write; excluded from CMS list",
            "400 business; 422 structural",
            "tests/unit/api/test_news_access.py",
        )
    if method == "GET" and path.startswith(PROTECTED_GET_PREFIXES):
        return AccessRule(
            "protected GET exception",
            "authenticated/scoped",
            "cookie tenant",
            "tenant/role scoped",
            "401",
            "200",
            "403 or tenant-scoped",
            "400 malformed",
            tests,
        )
    if method == "POST" and path == "/api/auth/logout":
        return AccessRule(
            "protected write",
            "authenticated",
            "cookie tenant",
            "self",
            "401",
            "200",
            "N/A",
            "400 malformed",
            tests,
        )
    if method == "GET":
        return AccessRule(
            "public read",
            "all",
            "X-Equestrian-Service-Key or CMS cookie",
            "tenant scoped",
            "401 missing/invalid selector",
            "200",
            "tenant isolated",
            "400 malformed",
            tests,
        )
    if method in {"POST", "PATCH", "DELETE"}:
        success = "201/200/204"
        return AccessRule(
            "protected write",
            "authenticated + endpoint scope",
            "CMS cookie tenant",
            "tenant scoped",
            "401",
            success,
            "403/404 without existence leak",
            "400 malformed/domain validation",
            tests,
        )
    raise AssertionError(f"Unclassified route: {method} {path}")


def inventory(app: FastAPI) -> list[tuple[str, str, AccessRule]]:
    rows = []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
            rows.append((method, route.path, classify(method, route.path)))
    return sorted(rows, key=lambda row: (row[1], row[0]))


def render(app: FastAPI) -> str:
    rows = inventory(app)
    header = (
        "| method | path | access class | roles | tenant selector | owner rule | "
        "without auth | with auth | foreign | validation | tests |"
    )
    separator = "|---|---|---|---|---|---|---|---|---|---|---|"
    lines = [
        "# Generated backend route access inventory",
        "",
        "Generated from the registered FastAPI router graph. Do not edit manually.",
        "",
        f"Route entries: **{len(rows)}**",
        "",
        header,
        separator,
    ]
    for method, path, rule in rows:
        values = (
            method,
            f"`{path}`",
            rule.access_class,
            rule.roles,
            rule.tenant_selector,
            rule.owner_rule,
            rule.without_auth,
            rule.with_auth,
            rule.foreign,
            rule.validation,
            rule.tests,
        )
        lines.append(
            "| " + " | ".join(value.replace("|", "\\|") for value in values) + " |"
        )
    return "\n".join(lines) + "\n"


def write(app: FastAPI, destination: Path) -> None:
    destination.write_text(render(app), encoding="utf-8")
