# Запуск пяти сервисов и интеграционные проверки

## Требования

Python 3.12, Docker Desktop с работающим Docker Engine, доступ к реестрам образов.
Нужны свободные локальные порты 8101–8105, 55432, 59000. Не запускайте ручной стек
одновременно с e2e-тестами: тесты сами поднимают и останавливают пять процессов.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python scripts/init_integration_env.py
docker compose --env-file .env.integration -f compose.integration.yml up -d --wait
RUN_E2E=1 .venv/bin/python -m pytest -q --tb=short
```

Генератор создаёт `.env.integration` с правами 0600, не выводит секреты и не
перезаписывает существующий файл. Для повторного запуска используйте уже
созданный файл: PostgreSQL и MinIO сохраняют данные в именованных томах, поэтому
самовольная смена паролей в `.env.integration` не меняет пароль существующей БД.

Тестовая Compose-конфигурация содержит **только PostgreSQL и MinIO**. Прикладные
сервисы запускаются реальными отдельными процессами Uvicorn, REST-вызовы идут
по TCP. Нет SQLite, эмулятора S3 или MockTransport в `tests/e2e`.
Тесты оставляют объекты и события в тестовых томах; уникальные UUID исключают
коллизии между прогонами. TC-05 восстанавливает прежние значения правил в finally;
версия монотонно растёт. Это отдельная тестовая БД, не рабочее хранилище.

## Образы и доступ

PostgreSQL: `postgres:16-alpine`. MinIO:
`ghcr.io/coollabsio/minio:RELEASE.2025-04-22T22-12-26Z`, закреплённый в Compose
по digest `sha256:a4938f37f1be1841b8e7b627ad0207b265345fd0d063e42d7410c78af0e63e68`.
Это [публичный пакет Coollabs](https://github.com/coollabsio/minio/pkgs/container/minio),
сторонняя дистрибуция MinIO. При проверке `minio/minio` в Docker Hub вернул
pull access denied, Quay — 401. Замена реестра указана явно, продукт хранилища
остался MinIO. Версия и digest проверенного образа зафиксированы для воспроизводимости;
проверка цепочки поставки и аудит уязвимостей в этот этап не входили.

В тестовой конфигурации БД и MinIO доступны **только на loopback**. Docker-сеть
bridge необходима, чтобы локальные Python-процессы могли обращаться к этим портам.
`internal: true` в данной версии Docker не публиковал порты на хост.
В полноценном контейнерном развёртывании внутренние сервисы и хранилища будут
на закрытой сети без публикации портов. Здесь доверенная граница — локальный
компьютер разработчика; локальный администратор имеет доступ к тестовым секретам.

MinIO console наружу не опубликована. Тестовые MinIO credentials доступны только
Router и проверяющему тестовому процессу. Для упрощения учебного стенда Router,
Validator и Audit используют одну БД с отдельными таблицами; полноценное
разделение прав на уровне PostgreSQL и отдельная MinIO service account отложены
до контейнерного развёртывания. Ingestion не получает DATABASE_URL и ключи подписи.

## Ручная демонстрация

После запуска инфраструктуры:

```bash
.venv/bin/python scripts/local_stack.py
```

В другом терминале загрузите секреты из локального файла (не отправляйте его в Git):

```bash
set -a
source .env.integration
set +a
curl -sS http://127.0.0.1:8101/api/upload \
  -H "Authorization: Bearer $APP_USER_TOKEN" \
  -F 'file=@demo/tc01_valid.json' -F 'declared_format=JSON' \
  -F 'metadata={"source":"manual"}'
curl -sS http://127.0.0.1:8101/api/events -H "Authorization: Bearer $APP_USER_TOKEN"
curl -sS http://127.0.0.1:8101/api/alerts -H "Authorization: Bearer $APP_USER_TOKEN"
curl -sS 'http://127.0.0.1:8101/api/objects?destination=MAIN' -H "Authorization: Bearer $APP_USER_TOKEN"
curl -sS 'http://127.0.0.1:8101/api/objects?destination=QUARANTINE' -H "Authorization: Bearer $APP_USER_TOKEN"
```

Воспроизводимые сценарии:

| Сценарий | Файл / запрос | Заявленный формат | Ожидается |
|---|---|---|---|
| TC-01 | `demo/tc01_valid.json` | JSON | MATCH, VALID, MAIN |
| TC-02 | `demo/tc02_xml_as_json.json` | JSON | BLOCK, QUARANTINE |
| TC-03 | `demo/tc03_unknown.dat` | TXT | BLOCK, QUARANTINE |
| TC-04 | `demo/tc04_invalid_schema.json` | JSON | MATCH, INVALID, QUARANTINE |
| TC-05 | PUT правил с APP_USER_TOKEN | — | 403, RULE_CHANGE_DENIED, правила прежние |

```bash
# TC-05: пользователь не может менять правила
curl -sS -X PUT http://127.0.0.1:8101/api/rules \
  -H "Authorization: Bearer $APP_USER_TOKEN" -H 'Content-Type: application/json' \
  -d '{"max_value":10,"txt_max_lines":1000}'
# Администратор может ужесточить предел значения
curl -sS -X PUT http://127.0.0.1:8101/api/rules \
  -H "Authorization: Bearer $APP_ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"max_value":10,"txt_max_lines":1000}'
# Вернуть исходные значения перед демонстрацией TC-01
curl -sS -X PUT http://127.0.0.1:8101/api/rules \
  -H "Authorization: Bearer $APP_ADMIN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"max_value":1000000,"txt_max_lines":1000}'
```

Для повтора одной загрузки передавайте одинаковый `Idempotency-Key` в заголовке.
Статус подтверждённой записи: `GET /api/objects/{object_id}`. Отсутствие receipt
не доказывает отсутствие завершившейся операции при сетевом сбое.

## Проверка компонентов

| Компонент | Health | Метрики |
|---|---|---|
| Ingestion | `http://127.0.0.1:8101/health` | порт 8101, `/metrics` |
| Format Guard | `http://127.0.0.1:8102/health` | порт 8102, `/metrics` |
| Schema Validator | `http://127.0.0.1:8103/health` | порт 8103, `/metrics` |
| Storage Router | `http://127.0.0.1:8104/health` | порт 8104, `/metrics` |
| Audit & Alert | `http://127.0.0.1:8105/health` | порт 8105, `/metrics` |

```bash
curl --fail http://127.0.0.1:8101/health
curl --fail http://127.0.0.1:8102/health
curl --fail http://127.0.0.1:8103/health
curl --fail http://127.0.0.1:8104/health
curl --fail http://127.0.0.1:8105/health
curl --fail http://127.0.0.1:8102/metrics
docker compose --env-file .env.integration -f compose.integration.yml ps
docker compose --env-file .env.integration -f compose.integration.yml exec postgres pg_isready -U formatguard -d formatguard
docker compose --env-file .env.integration -f compose.integration.yml exec minio mc ready local
```

`/health` — liveness процесса, не обещание доступности всей цепочки. При старте
сервисы с БД проверяют её и создают таблицы; Router также проверяет/создаёт buckets.
Недоступность хранилища останавливает запуск. После старта отказ зависимости
обрабатывается в запросе как 503/BLOCK.

Новые сервисы экспортируют `service_requests_total{service,status}`,
`service_errors_total{service}`, `service_request_duration_seconds{service}`.
Метрики Guard сохранены. Prometheus и Grafana на этом этапе не разворачиваются.

## Завершение

`Ctrl+C` останавливает ручной стек. Pytest самостоятельно завершает процессы
после проверки. Инфраструктуру можно остановить без удаления томов:

```bash
docker compose --env-file .env.integration -f compose.integration.yml stop
```

Простой прогон `.venv/bin/python -m pytest` запускает unit/contract-тесты и явно
пропускает e2e без `RUN_E2E=1`. Такой прогон **не подтверждает** запись в хранилища.
