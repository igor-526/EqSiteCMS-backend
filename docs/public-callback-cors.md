# Public callback CORS contract

`SplitCORSMiddleware` содержит immutable allowlist только для пары
`POST /api/callback_requests`. Actual request и preflight классифицируются по
точному ASGI path; для preflight effective method берётся из
`Access-Control-Request-Method`.

| Origin / request | Result |
|---|---|
| consumer, exact POST preflight | `200`, ACAO `*`, methods `POST, OPTIONS`, headers `Content-Type, X-Equestrian-Service-Key`, max-age `600`, без credentials |
| consumer, exact actual POST | `410` + ACAO `*`, без credentials |
| CMS allowlisted origin | reflected ACAO, credentials, `Vary: Origin` |
| unknown public requested header | `400`, без ACAO |
| CMS contact GET/list/detail или machine route | strict CORS, без consumer ACAO; auth остаётся обязательной |
| другой write/path | прежний strict CORS |
| request без `Origin` | CORS headers не добавляются |

Legacy backend POST не читает body и не проверяет selector/cookie: даже
malformed JSON возвращает `410`, `Cache-Control: no-store`, без redirect,
DB writes или producer fallback. CORS-классификация и preflight сохранены.
Новые формы отправляют прежний DTO напрямую на public URL callback-service
в РФ (`POST /api/callback_requests`, non-secret `X-Equestrian-Service-Key`,
`credentials=omit`, `cache=no-store`); его `201`/`401`/`422` не относятся
к отключённому backend intake.

Все callback success/error/preflight ответы: `Cache-Control: no-store`,
`X-Accel-Buffering: no`. Error body содержит только fixed code, без request input,
query, peer URL/response или debug traceback. CMS error responses (включая `500`)
сохраняют reflected ACAO/credentials/Vary; foreign origins не получают ACAO на
contact GET или service routes. `GET /api/callback_requests/statuses` остаётся
public registry; его consumer preflight и GET сохраняют wildcard без credentials.

Контакты проходят только транзитом через typed private peer adapter. Настройки
`CALLBACK_SERVICE_URL`/`CALLBACK_PEER_SERVICE_KEY`/`CALLBACK_PEER_TIMEOUT` описаны в
README; private registry вызывается с IP→key, без tenant. Backend Sentry и логирование
scoped защищены ранним ASGI boundary. До внешнего deployment ingress должен
отключить cache, request-body disk buffering, body/query access logs и tracing для
callback traffic: один response header не закрывает эти deployment prerequisites.

## PostgreSQL discovery evidence (2026-08-25)

Перед дальнейшими live smoke была повторена read-only discovery-проверка:

```text
primary labels project=eqsitecms + service=db: no match
fallback exact name: eqsitecms-db
container id: 7c720ddc783d
image: postgres:16
compose project label: eqsitecms-core
compose service label: db
POSTGRES_DB: eqsitecms
POSTGRES_USER: eqsitecms
published port: 5433 -> 5432/tcp
network aliases: eqsitecms-db, db
```

Evidence получен свежими `docker ps` и `docker inspect`; пароль и прочие secret
values не выводились и не фиксировались. Эти значения являются диагностическим
snapshot, а не конфигурацией или хардкодом для тестов.
