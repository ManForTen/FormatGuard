# Format Guard в Minikube на macOS

## 1. Виртуальная инфраструктура

Docker Desktop предоставляет Linux-среду на macOS. Драйвер Docker запускает узел Minikube в контейнере внутри этой среды. Отдельная настройка VirtualBox или Xen не требуется. На Apple Silicon используйте утилиты и образы arm64. Кластер одноузловой. Замена Pod не обеспечивает отказоустойчивость при потере самого узла.

Работайте из корня проекта в доверенном терминале. Проверьте ресурсы Docker Desktop и текущее окружение.

```bash
sysctl hw.memsize hw.ncpu
docker info --format '{{.OperatingSystem}} {{.NCPU}} {{.MemTotal}}'
docker compose ps
kubectl version --client
kubectl config get-contexts
helm version
```

Helm необязателен. Для установки Minikube можно использовать `brew install minikube`. На данном стенде использован локальный бинарный файл. Для воспроизведения с нуля на Apple Silicon выполните команды в отдельном каталоге загрузки проекта.

```bash
mkdir -p .runtime
curl -fL https://storage.googleapis.com/minikube/releases/v1.39.0/minikube-darwin-arm64 -o .runtime/mk.download
echo '78ad8f2f3b35a81e9c2501b1a65961c1521aa4c76fbbe1b5409053db49e29bcd  .runtime/mk.download' | shasum -a 256 -c -
```

Только при результате OK выполните `install -m 755 .runtime/mk.download .runtime/mk`. Для уже установленной утилиты из PATH замените значение MINIKUBE на minikube.

```bash
export MINIKUBE="$PWD/.runtime/mk"
"$MINIKUBE" version
"$MINIKUBE" profile list
kubectl config current-context
"$MINIKUBE" start -p format-guard --driver=docker --cpus=4 --memory=5120 --cni=calico --keep-context --kubernetes-version=v1.37.0
"$MINIKUBE" status -p format-guard
kubectl --context=format-guard get nodes -o wide
kubectl --context=format-guard -n kube-system get pods
```

При первом запуске отсутствие профилей ожидаемо. Если профиль уже принадлежит другому проекту, остановитесь и проверьте его назначение. Флаг --keep-context оставляет текущий контекст kubectl прежним. Во всех командах ниже контекст задан явно. Дождитесь Ready узла, Calico и CoreDNS. При сетевых сбоях повторите start с тем же профилем. Не удаляйте кластер или тома.

На тестовой машине 8 CPU и 16 ГиБ, из них Docker Desktop видит 8 CPU и около 7,75 ГиБ. Выделено 4 CPU и 5 ГиБ. Суммарные requests восьми рабочих контейнеров составляют 750m CPU и 1088 MiB без системных Pod. Две дополнительные реплики Guard требуют ещё 150m и 192 MiB. Это оставляет резерв для системных компонентов и последующего мониторинга. Перед его установкой проверьте фактический Allocatable и Allocated resources через `kubectl --context=format-guard describe node format-guard`.

## 2. Подготовка образов

Для готовых локальных образов этапа 4 достаточно выполнить из корня проекта

```bash
export MINIKUBE="$PWD/.runtime/mk"
sh scripts/k8s_images.sh
"$MINIKUBE" -p format-guard image ls | grep formatguard
```

При первой сборке вместо этого используйте `sh scripts/k8s_images.sh build`. Для сборки нужен заполненный Compose .env. Если его нет, один раз выполните `python3 scripts/init_compose_env.py`. Запуск Compose не требуется. Скрипт использует Dockerfile из compose.yml, добавляет локальные теги stage5-v1 и загружает восемь образов через minikube image load. В Kubernetes установлено imagePullPolicy Never. При изменении кода обновите тег в скрипте и манифестах. Локальный тег обозначает версию стенда, он не гарантирует неизменность образа. Ограничения сборки MinIO приведены в [инструкции Docker](DOCKER_DEPLOYMENT.md).

## 3. Секреты и применение

```bash
# Только один раз для нового стенда
python3 scripts/k8s_secrets.py init
git check-ignore .env.k8s
# При каждом развёртывании
sh scripts/k8s_apply.sh
```

Независимые случайные значения находятся в .env.k8s с правами 0600. Не публикуйте файл, не заменяйте его при повторном запуске и храните резервную копию отдельно от Git. Скрипт читает имена и шаблоны из k8s/secret-keys.json, передаёт восемь отдельных immutable Secret в kubectl через stdin. В аргументах процессов и YAML в Git нет действительных ключей. Доступ администратора к Kubernetes требует доверия. Secret сам по себе не гарантирует шифрование диска.

Скрипт применяет Namespace, затем политики и Service, ConfigMap и Secret. ConfigMap postgres-init создаётся из существующего docker/postgres.sql. Два StatefulSet используют стабильные имена и отдельные headless Service. После их готовности запускаются шесть Deployment. Контейнеры с доступом к БД ожидают TCP-порт PostgreSQL через init container. PostgreSQL выполняет SQL при первом создании базы. В MinIO startupProbe выполняет setup до первого успеха, создавая bucket formatguard-main и formatguard-quarantine и права fg-router. Веб-образ выполняет миграции, bootstrap_web, collectstatic и запускает Gunicorn. Существующие пароли при рестарте не сбрасываются.

Каждый StatefulSet запрашивает отдельный PVC на 2 GiB с ReadWriteOnce через стандартный StorageClass Minikube. Данные не переносятся из Docker Compose. Перезапуск Pod использует прежний PVC. Локальный provisioner не заменяет резервное копирование.

## 4. Доступ и политика сети

В терминале для доступа к интерфейсу выполните

```bash
kubectl --context=format-guard -n format-guard port-forward --address 127.0.0.1 service/web 18080:8000
```

Откройте [Django](http://127.0.0.1:18080/). Для admin и user используются WEB_ADMIN_PASSWORD и WEB_USER_PASSWORD из .env.k8s. Используйте отдельное окно браузера, чтобы не смешать cookie с Compose. После замены Pod web запустите port-forward заново. Ctrl+C закрывает только локальный туннель.

Все Service внутренние. Политика по умолчанию блокирует вход и выход. Для приложений разрешён DNS в kube-system по TCP/UDP 53. Остальные разрешения симметричны для источника и назначения.

| Источник | Разрешённые назначения |
|---|---|
| web | Все пять API для проверки здоровья и запросов через Ingestion, PostgreSQL |
| ingestion | Guard, Validator, Router, Audit |
| format-guard | Validator, Router, Audit |
| schema-validator | Router, Audit, PostgreSQL |
| storage-router | Audit, PostgreSQL, MinIO |
| audit-alert | PostgreSQL |

Порты API, PostgreSQL и MinIO соответственно 8000, 5432 и 9000. NetworkPolicy ограничивает соединения на уровне портов. Проверку полномочий, подписей и SHA-256 выполняют микросервисы. Для будущего мониторинга потребуется отдельная политика с селекторами доверенных Pod и namespace сборщика. Сейчас /metrics проверяется из web. Доступ к kubectl exec и port-forward должен оставаться у оператора стенда.

## 5. Проверки

В другом терминале из корня проекта задайте функцию

```bash
fgkubectl() { kubectl --context=format-guard -n format-guard "$@"; }
fgkubectl get ns format-guard
fgkubectl get pods,deploy,sts,svc,pvc,networkpolicy
fgkubectl describe pod -l app=format-guard
fgkubectl get events --sort-by=.metadata.creationTimestamp
fgkubectl logs deploy/format-guard --tail=20
fgkubectl exec deploy/web -- python -c "import httpx; print(httpx.get('http://format-guard:8000/metrics').raise_for_status().text)"
```

Установите зависимости в виртуальную среду проекта при необходимости. Проверку запускайте с одной репликой каждого приложения, стандартными правилами и работающим port-forward. Она прерывает обслуживание и оставляет тестовые объекты.

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -u scripts/check_k8s.py
```

Скрипт проверяет TCP-доступ, TC-01–05, содержимое двух bucket и аудит, поочерёдно уменьшает до нуля число реплик Guard и Validator и восстанавливает их, масштабирует Guard, удаляет один Pod и проверяет замену. Затем перезапускает StatefulSet и сверяет данные. Для ручной демонстрации после завершения скрипта используйте команды ниже.

```bash
fgkubectl scale deployment/format-guard --replicas=3
fgkubectl rollout status deployment/format-guard
fgkubectl get pods -l app=format-guard
POD=$(fgkubectl get pod -l app=format-guard -o jsonpath='{.items[0].metadata.name}')
fgkubectl delete pod "$POD"
fgkubectl wait --for=condition=Ready pod -l app=format-guard --timeout=180s
fgkubectl get pods -l app=format-guard
fgkubectl scale deployment/format-guard --replicas=1
fgkubectl rollout status deployment/format-guard
```

При прерывании проверки восстановите исходный размер через `fgkubectl scale deployment/format-guard deployment/schema-validator --replicas=1`. Для остановки профиля с сохранением данных используйте `"$MINIKUBE" stop -p format-guard`. Запускайте его снова той же командой start с --keep-context.
