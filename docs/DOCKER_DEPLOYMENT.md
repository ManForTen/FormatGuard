# Format Guard в Docker Compose

## Первый запуск

Работайте из корня проекта в доверенной локальной среде. Нужны Docker Desktop или Docker Engine с BuildKit и современным Compose, Python 3 для генерации секретов, доступ при сборке к Docker Hub, GitHub, Go modules и PyPI. Первая компиляция MinIO может занять несколько минут. Для обычного запуска виртуальная среда Python не нужна.

1. Освободите порт 8000 либо добавьте строку `WEB_PORT=8080` в созданный ниже файл. Остановите отдельный тестовый стенд, если не нужны его опубликованные порты.
2. Если в корне нет `.env`, выполните `python3 scripts/init_compose_env.py`. Генератор читает список ключей из `.env.example`, создаёт отдельные случайные значения по 32 байта и файл с правами 0600. Повторный запуск не перезаписывает файл. Если файл уже есть, сохраните его и дополните недостающие пароли, токены и ключи независимыми значениями `python3 -c 'import secrets; print(secrets.token_hex(32))'`. Не заменяйте действующие секреты при рестарте. Адреса и роли задаёт compose.yml. Проверьте, что переменные оболочки не переопределяют значения из файла.
3. Проверьте обязательные переменные без вывода секретов командой `docker compose config --quiet`. Запустите всю систему одной командой.

```bash
docker compose up -d --build
```

Можно разделить сборку и запуск.

```bash
docker compose build
docker compose up -d
docker compose ps
```

4. Дождитесь восьми состояний healthy или используйте `docker compose up -d --wait`. Откройте [веб-интерфейс](http://127.0.0.1:8000/) на выбранном порту. Логины user и admin используют начальные пароли WEB_USER_PASSWORD и WEB_ADMIN_PASSWORD из `.env`. Изменение этих переменных не сбрасывает пароль существующей записи. Не передавайте файл, полный вывод inspect, config или необработанные журналы вместе с отчётом.

## Что запускается

| Сеть | Контейнеры | Назначение |
|---|---|---|
| frontend | web | Только 127.0.0.1 на хосте |
| api | web и пять FastAPI | Внутренние REST, /health и /metrics на 8000 |
| db | postgres, web, audit-alert, schema-validator, storage-router | PostgreSQL на 5432 |
| objects | minio, storage-router | S3 на 9000 |

Последние три сети имеют internal=true. Запись в MAIN требует подписанных результатов и совпадения SHA-256. Сетевая изоляция дополняет служебную аутентификацию. Пользователи с доступом к Docker могут читать окружение контейнеров и управлять сетями. Стенд использует HTTP и предназначен для локального обучения.

При пустом томе formatguard_postgres-data PostgreSQL создаёт базу formatguard, затем docker/postgres.sql создаёт роли и схемы. Router имеет доступ к чтению правил и право UPDATE только на фиксированный ключ singleton для SELECT FOR SHARE. Сервисы создают свои таблицы при старте. Django применяет миграции, создаёт отсутствующие учётные записи, собирает статику и запускает Gunicorn.

В томе formatguard_minio-data MinIO хранит formatguard-main и formatguard-quarantine. При первой успешной проверке готовности после старта утилита setup создаёт отсутствующие bucket и настраивает пользователя fg-router. Политика разрешает просмотр списка, получение расположения bucket, чтение и запись объектов без удаления. Маркер готовности находится в tmpfs. Только MinIO получает пароль владельца. Старые тома проекта formatguard-integration существуют отдельно. Данные между стендами автоматически не переносятся.

## Диагностика и проверка

```bash
docker compose ps
docker compose logs
docker compose logs --tail=50 web ingestion format-guard schema-validator storage-router audit-alert
docker stats
docker network ls
docker volume ls
docker compose exec postgres pg_isready -U postgres -d formatguard
docker compose exec minio minio --version
docker compose exec web python -c "import httpx; print(httpx.get('http://format-guard:8000/health').json())"
docker compose exec web python -c "import httpx; print(httpx.get('http://format-guard:8000/metrics').raise_for_status().text)"
```

Для выхода из docker stats нажмите Ctrl+C. При ошибке запуска начните с журналов первой нездоровой зависимости. После изменения пароля в .env существующий PostgreSQL не запускает SQL инициализации повторно. Восстановите согласованные реквизиты. Не удаляйте тома. При ошибке загрузки исходников проверьте доступ к реестрам и контрольную сумму, сохраняя проверку SHA-256.

Для автоматической проверки нужны Python 3.12 и HTTPX на хосте. Используйте окружение проекта или создайте его командами ниже.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -u scripts/check_compose.py
```

**Проверка прерывает обслуживание.** Запускайте её без других пользователей на учебном стенде с исходными правилами и начальным паролем admin. Скрипт выполняет реальные запросы через Django, читает MinIO из Router, сверяет PostgreSQL, останавливает по одному Guard и Validator, затем весь проект и запускает его снова. Записи остаются для анализа. Если проверку прервали, выполните `docker compose up -d --wait`.

Для штатной остановки с сохранением томов выполните следующую команду.

```bash
docker compose stop
```

Повторный запуск выполняется через `docker compose up -d`. Не используйте down -v и очистку томов. Регрессионный набор работает отдельно с compose.integration.yml и .env.integration по инструкции README.

## Происхождение MinIO

В неизменённом compose.integration.yml закреплена сторонняя сборка [Coollabs](https://github.com/coollabsio/minio) из GHCR.

```text
ghcr.io/coollabsio/minio:RELEASE.2025-04-22T22-12-26Z@sha256:a4938f37f1be1841b8e7b627ad0207b265345fd0d063e42d7410c78af0e63e68
```

[Рецепт сборки издателя](https://github.com/coollabsio/minio/blob/main/Dockerfile) описывает компиляцию на Go. Digest фиксирует артефакт. Соответствие конкретного бинарного файла исходникам и подпись издателя независимо не подтверждены.

Полный стенд собирает собственный образ из [официального коммита MinIO](https://github.com/minio/minio/commit/0d7408fc9969caf07de6a8c3a84f9fbb10a6739e) того же релиза. В docker/minio/Dockerfile зафиксированы SHA-256 архива, digest базовых образов, Go 1.24.13 и проверка модулей. Для повторной сборки используйте `docker compose build minio`. Побайтовое совпадение образов не проверялось. [Репозиторий MinIO](https://github.com/minio/minio) архивирован, лицензия GNU AGPLv3. Релиз 2025 года выбран для совместимости в изолированной лаборатории. Перед внешним применением потребуется отдельно оценить поддержку, обновления безопасности и условия лицензии.
