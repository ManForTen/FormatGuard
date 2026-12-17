# Мониторинг Format Guard на macOS

## 1. Проверка стенда

Выполняйте команды из корня проекта. Требуется готовый [стенд этапа 5](KUBERNETES_DEPLOYMENT.md), kubectl, Docker Desktop, curl и openssl. Скрипты используют профиль format-guard с Docker Driver и Calico. Контекст по умолчанию не меняется.

```bash
.runtime/mk status -p format-guard
docker compose ps
docker stats --no-stream format-guard
kubectl --context=format-guard get nodes
kubectl --context=format-guard -n format-guard get pods
kubectl --context=format-guard describe node format-guard
```

Контейнер узла ограничен 4 CPU и 5 ГиБ. Kubernetes и Node Exporter видят также ресурсы Linux VM Docker Desktop. Для оценки запаса проверьте именно лимит контейнера через docker stats. В испытании Compose оставался запущен. При нехватке памяти можно отдельно согласовать его временную остановку. Скрипты не останавливают Compose и не пересоздают Minikube.

## 2. Helm и развёртывание

Для Apple Silicon используется [Helm v3.19.4](https://github.com/helm/helm/releases/tag/v3.19.4). Локальный установщик проверяет SHA-256 архива до распаковки и не меняет системный PATH.

```bash
bash monitoring/install-helm.sh
export PATH="$PWD/.runtime:$PATH"
helm version
bash monitoring/deploy.sh
```

Выбран [kube-prometheus-stack 96.6.0](https://github.com/prometheus-community/helm-charts/releases/tag/kube-prometheus-stack-96.6.0) с проверкой SHA-256 по [индексу проекта](https://prometheus-community.github.io/helm-charts/index.yaml). Версии подчинённых чартов и образов зафиксированы архивом. Если проверка контрольной суммы прервала запуск, проверьте источник и повторно скачайте повреждённый архив в .runtime. Не обходите проверку.

Установка требует прав на CRD и RBAC. Релиз fg размещается в monitoring. Отключены штатные объёмные наборы правил и Dashboard, лишние сборщики управляющей плоскости и вебхук оператора. Его служебный TLS listener и собственный ServiceMonitor не используются. Kubelet опрашивается напрямую с проверкой TLS и авторизацией ServiceAccount. Скрипт извлекает только второй публичный сертификат из цепочки доверенного узла Docker, проверяет имя format-guard и срок действия, создаёт ConfigMap kubelet-ca. В чарте задан сервер format-guard и insecureSkipVerify=false. При замене CA повторите установку после проверки доверенного узла. Способ рассчитан на одноузловой профиль с этой цепочкой сертификатов.

Файл .env.grafana создаётся с правами 0600. Начальный логин admin, пароль в строке admin-password. Не публикуйте файл, Secret или вывод полного Helm manifest. Для просмотра пароля на macOS без вывода в терминал используйте

```bash
sed -n 's/^admin-password=//p' .env.grafana | tr -d '\n' | pbcopy
```

При сохранённой БД Grafana смена файла не сбрасывает пароль. Сохраните локальные секреты отдельно. Анонимный доступ и самостоятельная регистрация отключены.

## 3. Проверка и доступ

```bash
monctl() { kubectl --context=format-guard -n monitoring "$@"; }
helm --kube-context format-guard -n monitoring list
monctl get pods,svc,pvc
monctl get servicemonitor,prometheusrule
monctl wait --for=condition=Ready pod --all --timeout=12m
monctl get pods
```

Дождитесь всех шести Pod, включая создаваемые оператором Prometheus и Alertmanager. Первичная загрузка образов может занять несколько минут. В трёх отдельных терминалах оставьте запущенными нужные туннели.

```bash
kubectl --context=format-guard -n monitoring port-forward --address 127.0.0.1 svc/fg-grafana 13000:80
kubectl --context=format-guard -n monitoring port-forward --address 127.0.0.1 svc/fg-stack-prometheus 19090:9090
kubectl --context=format-guard -n format-guard port-forward --address 127.0.0.1 svc/web 18080:8000
```

- [Grafana](http://127.0.0.1:13000/) открывает панели по UID fg-services, fg-guard и fg-resources.
- [Prometheus Targets](http://127.0.0.1:19090/targets) показывает отдельные адреса Pod. При одной реплике Guard ожидается 12 целей, при трёх — 14. [Правила](http://127.0.0.1:19090/alerts) доступны в этом же интерфейсе.
- [Django](http://127.0.0.1:18080/checks/) показывает индивидуальные результаты структуры и размещения после входа.
- Для локальной проверки Alertmanager при необходимости выполните `monctl port-forward --address 127.0.0.1 svc/fg-stack-alertmanager 19093:9093` в терминале с функцией monctl. Получатель local не содержит внешних интеграций.

Все Service мониторинга имеют тип ClusterIP. Node Exporter использует сеть Linux-узла. Prometheus и Grafana не опубликованы на внешних интерфейсах. Ctrl+C завершает туннель. После замены Pod остановите устаревший процесс port-forward и запустите соответствующую команду снова.

## 4. Сбор, панели и ресурсы

Скрипт помечает только пять Service меткой fg-metrics=enabled. ServiceMonitor выбирает их в format-guard, ограничивает имена списком и переносит имя в метку app. Обнаружение EndpointSlice даёт отдельную цель для каждой реплики. Опрос /metrics каждые 10 с с тайм-аутом 4 с. Для инфраструктуры интервал 15 с. Отдельный cAdvisor не устанавливается. Данные контейнеров поступают с /metrics/cadvisor kubelet.

В format-guard добавлено одно разрешение TCP 8000 на пять API от Pod с обеими метками fg-scraper=prometheus и app.kubernetes.io/name=prometheus в monitoring. Политика действует на уровне порта. HTTP-пути защищены прежней служебной аутентификацией. Права на создание Pod и назначение меток должны быть ограничены. В monitoring вход к обычным Pod разрешён сборщику и Grafana на необходимые порты. Исходящие политики приложения остались прежними.

| Компонент | CPU request / limit | RAM request / limit | PVC |
|---|---|---|---|
| Prometheus | 150m / 800m | 320 / 640 MiB | 2 GiB |
| Grafana | 150m / 1200m | 288 / 768 MiB | 512 MiB |
| Alertmanager | 20m / 200m | 40 / 128 MiB | 256 MiB |
| Operator | 40m / 400m | 72 / 256 MiB | — |
| Node Exporter | 20m / 200m | 32 / 128 MiB | — |
| kube-state-metrics | 20m / 250m | 48 / 160 MiB | — |
| Каждый config-reloader | 5m / 100m | 16 / 64 MiB | — |

Prometheus хранит данные до 12 ч или 1 GB по первому достигнутому ограничению. Alertmanager хранит состояние 12 ч. Grafana использует SQLite с WAL. Источник Prometheus с UID fg-prometheus и JSON-панели подключаются автоматически. Для ручного импорта на другом стенде нужен тот же UID. После изменения JSON повторите deploy.sh и дождитесь обновления ConfigMap и файлового провайдера.

Суммы накопительных счётчиков относятся к текущим процессам. rate и increase вычисляются до суммирования по репликам. Для доли BLOCK за 5 минут числитель равен приросту проверок минус прирост MATCH. Оба счётчика есть сразу после запуска. Счётчик с конкретной причиной появляется только на первом событии. При нулевом знаменателе панель не рисует процент. Для ошибок промежуточный ряд fg:errors_by_pod:total привязывает ноль к наблюдаемому процессу до появления первой ошибки. Во время полного отказа отсутствие целей показано отдельно. Для гистограмм p95 вычисляется после суммирования скоростей по le. Оценки по окну зависят от границ опроса. Для точных итогов серии сравнивайте значения счётчиков до и после в рамках одной реплики.

## 5. Испытания и демонстрационные пороги

Используйте виртуальное окружение этапа 5 с httpx. Не запускайте сценарий одновременно с другими загрузками. Требуются исходные правила, одна реплика Guard, .env.k8s с рабочим паролем admin и туннели Django и Prometheus.

```bash
PYTHONPATH=scripts .venv/bin/python -c 'from check_k8s import network; network()'
.venv/bin/python -u scripts/check_monitoring.py
.venv/bin/python -u scripts/check_monitoring.py --series-only
```

Первая команда проверяет /health, /metrics, 401 и TCP-доступ. Вторая записывает реальные объекты и аудит, выполняет три прохода TC-01–04 и один TC-05, проверяет счётчики, временно масштабирует Guard до 3 и 0, проверяет отказ и возвращает 1 в finally. При жёстком прерывании восстановите состояние командой `kubectl --context=format-guard -n format-guard scale deploy/format-guard --replicas=1`. Последняя команда выполняет отдельную серию без масштабирования. Для воспроизведения порога лучше запускать её после пяти минут без других запросов.

| Правило | Условие |
|---|---|
| FormatGuardUnavailable | Нет доступных целей Guard 20 с, в том числе при исчезновении всех рядов up |
| FormatGuardBlockShare | Более 40% блокировок при оценке не менее 8 проверок за 5 мин, условие удерживается 20 с |
| FormatGuardErrors | Положительный прирост ошибок за 5 мин, условие удерживается 10 с |
| NodeHighCPU | Загрузка CPU по окну 2 мин выше 85% в течение 2 мин |
| NodeHighMemory | Доля занятой RAM выше 85% в течение 2 мин |

Пороги предназначены для демонстрации. Они не являются нормативами. Интервал оценки 10 с. После перехода Guard в ноль требуется время на исключение адресов из обнаружения и истечение for. Счётчики новых процессов начинаются заново. После замены самого Prometheus старые серии могут оставаться видимыми до истечения окна актуальности. Сверяйте состояние с kubectl и Targets.

Для проверки данных после серии запустите `.venv/bin/python scripts/check_dashboards.py` при работающих туннелях Grafana и Prometheus. Скрипт проверяет авторизацию, источник, активные цели, состояние правил, совпадение запросов из Grafana с JSON и наличие конечных значений на интервале последних 15 минут. Для другого окна задайте --end в Unix-секундах и --seconds в секундах. В окно должны попасть запросы и блокировки, иначе для отдельных причин и времени распознавания не будет данных. Изменения ConfigMap панелей могут появиться в Grafana через 1–2 минуты.
