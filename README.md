# Backend

Сервис бэкенда EqSiteCMS — основной API-сервер, обрабатывающий запросы от фронтенда и сайтов-потребителей.

## Стек

- Python 3.14.6
- FastAPI
- SQLAlchemy Core + asyncpg
- PostgreSQL 17
- Alembic
- NATS JetStream
- Sentry (опционально)
- Prometheus (production metrics во внутренней сети)

## Архитектура

```text
src/
├── api/             # HTTP-контракты (роутеры)
├── clients/         # внешние клиенты (NATS, etc.)
│   └── nats/        # NATS JetStream клиент и издатели
├── containers/      # DI-контейнер (dependency-injector)
├── core/            # сущности, схемы, протоколы и бизнес-логика
├── depends/         # сборка зависимостей FastAPI
├── models/          # SQLAlchemy Core tables
├── repositories/    # реализации repository protocols
├── migration/       # Alembic
├── utils/           # База данных и инфраструктурные утилиты
├── main.py
└── settings.py
```

## Запуск в Docker

```bash
cp .env.example .env
docker compose up --build
```

Compose дождётся PostgreSQL, применит миграции и запустит API на `http://localhost:8000`.
Swagger доступен на `http://localhost:8000/docs`.
Контейнеры объединяются в Compose-проект. Каталог `src` подключён как bind mount,
а Uvicorn автоматически перезапускает приложение при изменении исходного кода.

## Локальная разработка

```bash
cp .env.example .env
uv sync
docker compose up -d db nats
uv run alembic -c src/alembic.ini upgrade head
uv run uvicorn main:app --app-dir src --reload
```

```bash
make format
make lint
make test
```

## Интеграция Яндекса

`YANDEX_SERVICE_URL` — базовый URL приватного `yandex-service`, по умолчанию
`http://eqsitecms-yandex-service:8000` (см. `.env.example`). Peer credential не
передаётся; production требует сетевой изоляции peer. Backend обращается к
OAuth/привязкам Метрики только через этот сервис. Tenant определяется сессией пользователя;
все восемь `/api/yandex/**`, включая `POST auth/code`, требуют строго `SEO`.
OAuth exchange не является публичным callback API.

## История задач Метрики

`GET /api/seo/metrica/tasks` — Protected GET exception, только SEO:
anonymous `401`, без SEO `403` (включая ADMIN), обе проверки до query/peer.
`limit` — целое 1..100 (default 20), `offset` — целое ≥0 (default 0);
неверные параметры — `400` без peer. Selector браузера игнорируется.
Отдельный клиент обращается напрямую к `GET /api/metrica/tasks` по
`YA_METRICA_SERVICE_URL` (default `http://eqsitecms-ya-metrica-service:8000`).
Только actor.equestrian_id в `X-Equestrian-Id`, без Cookie/Authorization.
Timeout 4s, trust_env=false, без повторов/redirects; transport, любой статус
кроме 200, invalid JSON/DTO — нейтральный `502`, без тела peer.
Ответ `{items,total}`: item содержит только строковый `id`, `type`
(`parsing|merge|delete`), `status` (`queued|running|succeeded|failed|cancelled`),
`is_active` (boolean), `created_at` (RFC3339). Неизвестные поля отклоняются.
История всей конюшни, включая прежние привязки, доступна API без текущей
привязки; общий порядок задаёт peer, backend его не меняет.
Запуск остаётся через seo-service (`POST /api/seo/parse-jobs`), `202` не
подтверждает сохранение/исполнение задачи. Production isolation peer/БД —
отдельный блокирующий release gate; новые внешние порты не требуются.

## Доступ SEO и локальный smoke-профиль

Все 12 `/api/seo/**` и 8 `/api/yandex/**` требуют сессию и точную роль
`SEO`: anonymous/невалидная сессия — `401`, ADMIN/SUPERUSER/DEVELOPER/
USER_MANAGER без SEO и пустые scopes — `403` до peer и чтения тела.
SEO-only и SEO+ADMIN допускаются; административного override нет.
GET — исключения из Public Read: приватная аналитика, настройки и OAuth/PII.
Tenant берётся только из сессии, selector клиента игнорируется; чужие
blacklist/account UUID дают `404`, чужой OAuth state — `403`.
DTO, validation `400`, duplicate `409`, peer `502`, parse queue `503` сохранены.
Полная матрица: [generated inventory](docs/backend-route-inventory.md).

Peer API остаются Internal Trusted Network без пользовательских ролей и
credentials. Backend не пересылает cookie/Authorization. Peer и БД должны быть
изолированы от внешних callers до production; публичные consumer GET не меняются.

Seed SEO применяется штатным startup seeder. Действующим операторам роль
назначается явно через существующее управление scopes, без массового backfill.
Backend и CMS разворачиваются согласованно; переходного SEO OR ADMIN нет.

Только для локальной тестовой БД после seed, из `services/backend`:

```bash
PYTHONPATH=src uv run python -m maintain.provision_seo_smoke_user \
  --confirm-local-test-db --equestrian-id <UUID-существующей-тестовой-конюшни> \
  --credentials ../../.agents/skills/api-smoke-test/credentials.json \
                ../../.claude/skills/api-smoke-test/credentials.json
```

Команда создаёт active `seo` только с SEO, читает пароль через `password_ref=admin`
из каждого локального файла в памяти (оба пароля должны совпадать), штатно хеширует
и использует одну транзакцию с advisory lock. Пароль/DSN не передавать в shell и
не публиковать. Совместимый повтор — no-op без смены пароля; конфликт
username/tenant/roles/status — отказ без overwrite. Это не startup provisioning.

Откат: согласованно вернуть предыдущие backend и CMS. Неиспользуемый seed SEO
можно оставить; реальные назначения/пользователей автоматически не удалять.
Локальную fixture удаляет оператор только после проверки сохранённых ID
пользователя, tenant и связей, не по одному username; evidence хранить без секретов.

## API

| Метод | Путь | Назначение | Доступ |
|-------|------|------------|--------|
| GET | `/health` | Healthcheck | Public |
| POST | `/api/callback_requests` | Отключённый legacy intake: `410` до чтения тела, без redirect/fallback | Все |

### CORS для публичной callback-формы

Только точный runtime route `POST /api/callback_requests` является публичным
CORS write-исключением. Для consumer origin preflight разрешает `POST, OPTIONS`
и заголовки `Content-Type`, `X-Equestrian-Service-Key`, отвечает с
`Access-Control-Allow-Origin: *` без credentials. Неизвестный requested header
отклоняется. CMS origins по-прежнему получают reflected origin, credentials и
`Vary: Origin`. Trailing slash, detail/service routes, похожие prefixes и любые
иные write-запросы остаются в strict CORS режиме.

Legacy POST всегда возвращает `410` с `Cache-Control: no-store`, в том числе
без selector, с cookie/Bearer или malformed JSON: тело и авторизация не
разбираются, зависимости БД/producer не вызываются. CORS делает ответ читаемым
consumer. Новые формы должны обращаться напрямую к фиксированному public base
URL российского callback-service: `POST /api/callback_requests` с non-secret
`X-Equestrian-Service-Key`, `credentials=omit`, `cache=no-store`. Там сохраняются
прежние DTO (`phone` 1..63, optional `name` ≤127, optional `comment` ≤2000),
`201`, selector `401`, schema `422`. Автоматического переноса истории нет.

### Callback gateway: private peer и privacy

CMS list/detail/status/spam и service status/spam/delivery используют только HTTP
peer, без callback repository, producer, DB fallback, копий контактов или cache.
Старые PostgreSQL таблицы/записи не удаляются, история автоматически не переносится;
callback status seeder больше не запускается в backend runtime.

| Настройка | Контракт |
|---|---|
| `CALLBACK_SERVICE_URL` | Один фиксированный root URL **private** listener, без userinfo/path/query/fragment; production только HTTPS, dev допускает явно настроенный локальный HTTP |
| `CALLBACK_PEER_SERVICE_KEY` | Отдельный secret backend→RF, не `SERVICE_KEY` и не публичный tenant selector |
| `CALLBACK_PEER_TIMEOUT` | >0..4 секунды, default 4; полный request budget 10 секунд |

Без URL/key gateway возвращает безопасный `503`; невалидная peer-конфигурация,
transport/TLS/redirect/невалидный JSON/DTO — `502`, SQLite busy peer — `503`.
Нет retries/redirects/env proxy: TLS verify включён, `trust_env=false`.
Domain ошибки peer (`400`/`404`/`422`, tenant `401`) возвращаются без body peer.
Browser Cookie/Authorization/selector/XFF не пересылаются. Private hop отправляет
`X-Service-Key` и только actor tenant в `X-Equestrian-Id` для CMS; machine PATCH
сохраняет cross-tenant UUID contract и отдельный inbound `SERVICE_KEY`.
ADMIN/SUPERUSER и actor tenant проверяются **до peer**. Anonymous
`GET /api/callback_requests/statuses` получает registry через тот же защищённый
IP→key private hop, без tenant и без локальной копии.

Контактный DTO, включая полный delivery response, разрешён транзитом. Все callback
success/error/preflight responses имеют `Cache-Control: no-store` и
`X-Accel-Buffering: no`. Sensitive GET используют strict CMS CORS; только exact
statuses GET и legacy POST сохраняют consumer CORS. Ошибки callback возвращают
фиксированный code без input/peer response/URL, даже при `DEBUG=true`.
Ранний ASGI boundary отключает Sentry integrations/SQL/HTTP spans, locals,
breadcrumbs и capture для callback requests независимо от глобального Sentry.
Защитные event/transaction/breadcrumb hooks также отбрасывают callback telemetry.
Логи callback заменяются фиксированным diagnostic code, включая Uvicorn access/
ASGI scope и HTTP library query diagnostics; поведение остальных routes сохранено.

До deployment ingress/proxy **отдельно** должен отключить callback cache,
request-body disk buffering и body/query logging/tracing, уважать no-store и
применять private IP/firewall/TLS ограничения. `X-Accel-Buffering` управляет response
buffering, не request-body buffering. Внешние telemetry/backup inventory и реальный
paired smoke — INF/QG, не утверждение этой scoped unit-проверки. Notify endpoint и
повторное подключение event producer реализуются отдельным BE-2.

## NATS JetStream

Backend выступает в роли **Publisher** — публикует события в NATS JetStream.

| Stream | Subject | Назначение | Роль |
|--------|---------|------------|------|
| SITE_EVENTS | events.site.callback.requested | Публикация события запроса обратного звонка | исходящий |

### Конфигурация

| Переменная | Описание | Значение по умолчанию |
|------------|----------|----------------------|
| `NATS_SERVERS` | Список серверов NATS (через запятую) | `nats://localhost:4222` |
| `NATS_STREAM_SITE_EVENTS` | Имя stream для событий сайта | `SITE_EVENTS` |
| `NATS_SUBJECT_CALLBACK_REQUESTED` | Subject для событий обратного звонка | `events.site.callback.requested` |

Sentry включается через `SENTRY_ENABLED=true` и `SENTRY_DSN`. В production
Prometheus доступен внутри контейнера на `:9000/metrics`; port не публикуется на
host. Полная матрица настроек, проверка и rollback описаны в
[`docs/operations/observability.md`](../../docs/operations/observability.md).

### Защищённый callback notify (RF → backend → NATS)

`POST /api/service/callback_requests/notify` не использует CMS session, роли или
публичный tenant selector. Порядок до чтения body: socket/proxy IP allowlist →
отдельный `X-Service-Key` → закрытый JSON DTO (`extra=forbid`). Вне IP — 403,
без/с неверным ключом — 401, invalid JSON/schema — безопасный 422.

Обязательные поля: `event_id`, `equestrian_id`, `callback_request_id` (UUID),
`occurred_at` (aware datetime), `phone` (1..63); optional/null `name` (≤127),
`comment` (≤2000). Контакты передаются неизменёнными. Backend публикует прежний
`events.site.callback.requested` / `SITE_EVENTS`: payload содержит только
`occurred_at/equestrian_id/callback_request_id/phone/name/comment`, **без event_id**.
HTTP event_id становится `Nats-Msg-Id`, не callback_request_id. После корректного
PubAck (включая duplicate) — `202 {"event_id":"тот же UUID","status":"accepted"}`;
без подтверждения/при ошибке/timeout — safe503. Publication budget 3s, без retry.
Это не delivery ack; ограниченное окно dedup — не exactly-once. Backend не
выбирает recipients/channels и не проверяет необходимость доставки: этим владеет
notification-service. `notifications_delivered` не меняется. Нет DB persistence,
inbox, local fallback, импорта истории, purge/replay очередей.

Настройки: `CALLBACK_NOTIFY_SERVICE_KEY` — отдельный RF→backend SecretStr, не
`SERVICE_KEY` (notification→backend) и не `CALLBACK_PEER_SERVICE_KEY` (backend→RF).
`CALLBACK_NOTIFY_ALLOWED_CIDRS` — точные egress сети callback worker. Оба пусты:
notify закрыт (403), остальной gateway доступен; partial config/invalid CIDR/reuse
credentials блокирует startup. `TRUSTED_PROXY_CIDRS` независимо для backend;
пусто — socket-only. Запрещены DNS, wildcard, allow-all CIDR и mapped IPv6 CIDR;
обычные IPv4/IPv6 сети поддерживаются, mapped socket IP нормализуется в IPv4.
XFF используется только от trusted socket справа налево до ближайшего untrusted
hop; malformed/duplicate/all-trusted chain и конфликт Forwarded/X-Real-IP — 403.
От untrusted socket forwarding headers игнорируются. Без XFF остаётся socket IP.

Штатный `python src/main.py` задаёт `proxy_headers=False`. При прямом Uvicorn CLI
**обязательно `--no-proxy-headers`** (также за ingress), иначе app не знает raw peer.
INF должен обеспечить private ingress/firewall/TLS, замену/очистку входных headers,
cache OFF, request-body disk buffering OFF и отсутствие body/query/URL/proxy trace
в diagnostics. No-store и backend scoped privacy включают notify, но не заменяют
внешнюю ingress/observability политику. Реальный paired RF HTTP/NATS acceptance
выполняется отдельно INF/QG, unit publisher doubles его не доказывают.
