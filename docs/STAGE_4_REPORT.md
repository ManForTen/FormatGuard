# Этап 4. Контейнеризация Format Guard

17 декабря 2026 года. Docker Desktop, Linux arm64, Docker Compose v5.5.1. [Протокол измерений и идентификаторы объектов](STAGE_4_CHECKS.txt) · [Инструкция воспроизведения](DOCKER_DEPLOYMENT.md).

## Состав изменений

- Dockerfile в services/ingestion, services/format_guard, services/schema_validator, services/storage_router, services/audit_alert и web. Python 3.12, отдельные runtime-зависимости, UID 10001, проверки HTTP, передача сигналов завершения. В Compose включены init, удаление capabilities и запрет повышения привилегий для этих шести контейнеров.
- .dockerignore, compose.yml, обновлённый .env.example и scripts/init_compose_env.py. Секреты генерируются локально и передаются при запуске.
- docker/postgres.sql, docker/web.sh, docker/minio/Dockerfile и docker/minio/setup.go для подготовки ролей, миграций, статики, сборки MinIO из исходников и настройки доступа к двум bucket.
- scripts/check_compose.py, локальный README.md, docs/DOCKER_DEPLOYMENT.md, docs/STAGE_4_REPORT.md и docs/STAGE_4_CHECKS.txt.

Код пяти API, интерфейс, прежние тесты и compose.integration.yml сохранены.

## Фактический результат

Проверка docker compose config --quiet прошла. Команда docker compose up -d --build собрала семь образов, включая MinIO. PostgreSQL использует postgres:16-alpine. Все восемь контейнеров достигли healthy. Проверены вход через Django с CSRF, доступность JavaScript, ответы /health и метрики запросов /metrics пяти API из web. Запрос к /internal/route без служебной авторизации вернул 401. Проверка UID подтвердила запуск шести компонентов приложения без root.

По сведениям Docker о привязках портов опубликован только 127.0.0.1:8000. У PostgreSQL порт 5432/tcp указан как внутренний. К сети objects подключены только MinIO и Router. Проверка ограничена сетями и публикациями Docker на этом хосте.

### Сценарии через Django

| Опыт | Наблюдение | Независимая проверка |
|---|---|---|
| TC-01, JSON | MATCH, VALID | MAIN, в карантине отсутствует |
| TC-02, XML под видом JSON | BLOCK, NOT_RUN | QUARANTINE, в MAIN отсутствует |
| TC-03, неизвестные данные | BLOCK, NOT_RUN | QUARANTINE, в MAIN отсутствует |
| TC-04, неверная структура | MATCH, INVALID | QUARANTINE, в MAIN отсутствует |
| TC-05, изменение правил без полномочий | Внутренний ответ 403 | В PostgreSQL добавлено одно оповещение RULE_CHANGE_DENIED, правила прежние |
| Остановлен Format Guard | HTTP 503, BLOCK, NONE | UUID отсутствует в обоих bucket |
| Остановлен Schema Validator | HTTP 503, BLOCK, NONE | UUID отсутствует в обоих bucket |

Для TC-01–04 проверены байты объектов по SHA-256 исходных файлов из demo. При отказах использовался корректный файл TC-01. После каждого отказа зависимость запускалась снова. После docker compose stop и docker compose up -d --wait повторно проверены состояние восьми контейнеров, четыре объекта и их расположение, подтверждения Router, события аудита, правила и действующая сессия Django. Тома не удалялись.

### Регрессия

Отдельно на инфраструктуре compose.integration.yml с локальными процессами приложения выполнена команда

```bash
RUN_E2E=1 RUN_BROWSER=1 .venv/bin/python -m pytest -q --tb=short --junitxml=.runtime/stage4-regression.xml
```

174 теста прошли за 24,87 с, ошибок и пропусков нет. Включены 129 прежних тестов, 27 модульных тестов Django и 18 сквозных веб-тестов, включая три проверки Chromium. Было одно предупреждение об устаревшем API Starlette/AnyIO. Проверки полного Compose выполнены отдельным скриптом и в число 174 не входят. Интеграционный стенд остановлен с сохранением томов.

## Ограничения и дальнейшая работа

Происхождение бинарного файла стороннего образа GHCR нельзя установить только по digest. Для полного стенда выбран исходный код MinIO с проверкой архива. Ограничения старого релиза описаны в инструкции. Тег PostgreSQL и часть транзитивных зависимостей могут меняться. Проверялся штатный перезапуск, восстановление из резервной копии и авария диска не проверялись. Снимок docker stats отражает разовое измерение. Нагрузочный тест, Kubernetes и централизованный мониторинг остаются для следующих этапов.
