# Архитектура

Документ для команды: из чего состоит проект, где что лежит и кто что наполняет. Для статьи есть отдельный раздел [article/architecture.md](article/architecture.md) и рисунок без имён [figures/architecture.svg](figures/architecture.svg). Поля всех таблиц подробно описаны в [словаре данных](data/data-dictionary.md).

## Общая схема

![Общая схема](architecture.svg)

## Источники

| Источник | Что берём | Задачи |
|---|---|---|
| GitHub GraphQL API, поиск | выборка репозиториев: метаданные, topics, счётчики issues, PR и релизов, языки, деревья файлов в корне, `src` и `.github` (по ним флаги тестов, CI и Docker) | 1, 4, 5 |
| GitHub REST API | README; недельные коммиты и авторы (`/stats/contributors`); общее число контрибьюторов (`/contributors`) | 1, 2, 4, 5 |
| GitHub REST API, `/stargazers/history` | история звёзд по дням | 4 |
| GH Archive через публичную копию в ClickHouse (`github_events` на play.clickhouse.com) | готовые агрегаты событий по часам и месяцам: типы событий, аккаунты `[bot]` и остальные, прокси коммитов, новые репозитории; ограничения ряда - [gharchive-limits.md](gharchive-limits.md) | 1, 2 |
| GitHub Innovation Graph | разработчики, репозитории, пуши и темы по странам и кварталам | 1, 3 |
| World Bank API | население по странам и годам | 3 |

## Стек

| Участник | Стек |
|---|---|
| Рушкевич Станислав | Java 21 (Spring Boot, Maven, `java.net.http.HttpClient`, JdbcTemplate, Jackson, JUnit, Testcontainers), PostgreSQL + Flyway, Docker, GitHub Actions |
| Попов Елисей | Python (pandas, SQLAlchemy, scikit-learn, matplotlib), LLM для разметки |
| Сухарев Сергей | Java (HttpClient, Jackson, JDBC, Tablesaw, Apache Commons Math, XChart), SQL (PostgreSQL) |
| Скрипкарь Антон | Python (requests, pandas, statsmodels, scikit-learn / бустинг, matplotlib) |

## Схема БД (PostgreSQL 16)

Слои: `raw` - сырые ответы API в JSONB, `core` - очищенные таблицы, `marts` - представления под задачи.

| Таблица | Поля | Ключ | Наполняет | Читает |
|---|---|---|---|---|
| `raw.github_responses` | id, source, request_key, fetched_at, payload (jsonb); только ответы GraphQL | id | Стас (`github-repos`) | перечитать поля без API |
| `core.repos` | id (= databaseId), node_id, full_name, owner_type; description, homepage_url, language, languages, license, topics; stars, forks, watchers, счётчики issues, PR и релизов, contributors_total, size_kb; флаги is_fork, is_archived, is_template, is_mirror, is_empty, has_issues_enabled, has_tests, has_ci, has_docker, stats_truncated; created_at, pushed_at, archived_at, latest_release_at, collected_at | id | Стас (`github-repos`, `github-commits`) | все |
| `core.readmes` | repo_id, text (`NULL` - README нет), collected_at | repo_id → repos | Стас | Елисей |
| `core.repo_tree_entries` | repo_id, path, type: записи деревьев корня, `src` и `.github` | (repo_id, path) | Стас | Стас (проверка `has_*`), Елисей |
| `core.repo_commits_weekly` | repo_id, week (воскресенье, UTC), commits, contributors | (repo_id, week) | Стас (`github-commits`) | Антон, Сергей |
| `core.gh_activity_hourly` | ts_hour, event_type, is_bot, events, actors, commits | (ts_hour, event_type, is_bot) | Стас (`gharchive`) | Антон, Сергей |
| `core.gh_activity_monthly` | month, event_type, is_bot, events, actors, repos, commits | (month, event_type, is_bot) | Стас (`gharchive`) | Антон, Сергей |
| `core.countries` | country_code (ISO-2), iso3_code, name, region, is_aggregate | country_code | Сергей | Сергей |
| `core.innovation_graph` | country_code, year, quarter, developers, repositories, git_pushes | (country_code, year, quarter) | Сергей | Сергей |
| `core.innovation_graph_topics` | country_code, year, quarter, topic, pushers | (country_code, year, quarter, topic) | Сергей | Сергей |
| `core.population` | country_code, year, population (bigint) | (country_code, year) | Сергей | Сергей |
| `core.star_history_daily` | repo_id, day, new_stars | (repo_id, day) | Антон | Антон |
| `core.repo_labels` | repo_id, type, source (manual/llm/heuristic), labeled_by, labeled_at | (repo_id, source), repo_id → repos | Елисей | Елисей |
| `core.sample_population` | month, population: население месяцев создания по поиску | month | миграция V5 (запуск 19 `github-repos`) | витрины |
| `core.sample_windows` | window_from, window_to, month, repos, taken: окна выборки | window_from | миграция V5 | проверки качества |
| `core.sample_repositories` | repo_id, month: точный состав опубликованной выборки | repo_id | миграция V5 | `marts.repos_weighted` |
| `core.data_snapshots` | release, source, collected_from, collected_to, collection_week, note | release | миграция V5; локальный сбор добавляет свою строку | витрины (неполная неделя сбора) |
| `core.collection_runs` | id, source, started_at, finished_at, rows, status, error, params (jsonb), stats (jsonb) | id | все сборщики | стоимость сбора, отладка |
| `core.checkpoints` | source, key, value, updated_at | (source, key) | сборщики | сборщики (`--resume`) |

Витрины `marts` - повторяемые миграции `R__marts_*.sql`. Правила, общие для всех задач, записаны в них один раз:

| Представление | Что внутри | Задачи |
|---|---|---|
| `marts.repos_weighted` | выборка по `core.sample_repositories` с месяцем создания и весом «население месяца / размер выборки месяца» | все задачи по выборке |
| `marts.repos_by_year` | выборка по годам создания: численность и взвешенные доли признаков | 1 |
| `marts.repo_commits_monthly` | коммиты выборки по месяцам без недель до создания и без неполной недели сбора | 1, 2 |
| `marts.gh_activity_monthly_valid` | GH Archive за сопоставимый период 2018-01..2025-04 с отметкой неполных месяцев `known_gap` | 1, 2 |

Семантика полей:

- `is_bot` - автор события с суффиксом `[bot]` (GitHub Apps); автоматизация под обычными аккаунтами в него не попадает
- `commits` в `gh_activity_*` - сумма `least(push_distinct_size, 100)` по `PushEvent`; у остальных типов и с 2025-10 `NULL`. `actors` - приблизительное число уникальных логинов (`uniq`); по часам не суммируется, месячное значение считается отдельным запросом
- `repos.stars`, `forks`, `pushed_at`, `size_kb` - значения на момент `collected_at`; как признаки для прогноза не использовать, брать `star_history_daily` и `repo_commits_weekly` до даты отсечки
- `stats_truncated` - эвристический признак возможной обрезки списка авторов в `/stats/contributors` (ровно 100 авторов или около 500); такие ряды без оговорки не использовать
- `star_history_daily.new_stars` - новые звёзды за дневную корзину API (не кумулятивные); накопленное число: `SUM(new_stars) OVER (PARTITION BY repo_id ORDER BY day)`. `day` - метка корзины: UTC-дата исходного `week` плюс индекс `days[]`. Границы недели и дня API не гарантированы в UTC, поэтому эти значения нельзя считать точными UTC-днями или напрямую совмещать с воскресными UTC-неделями коммитов. При обновлении снимка прошлые значения могут измениться. Источник: [GitHub REST API](https://docs.github.com/en/rest/activity/starring?apiVersion=2026-03-10#get-repository-star-history).
- `countries.country_code` - ISO-2; у агрегатов World Bank (World, EU, группы по доходу) свои коды (`1W`, `ZH`), у них `is_aggregate = true` и `region` пустой. Коды Innovation Graph, которых нет в World Bank (`TW` и др.), добавлены в справочник миграцией
- `innovation_graph.developers` и `repositories` - на конец квартала, `git_pushes` - за квартал, `pushers` в `innovation_graph_topics` - уникальные разработчики страны, пушившие в репозитории с этим топиком. Метрика `NULL`, если GitHub её не опубликовал (меньше 100 разработчиков); в `innovation_graph` нет FK на `countries`, неизвестные коды сверяет сборщик
- строки `EU` в Innovation Graph - агрегат, с отдельными странами ЕС их суммировать нельзя

Схему задают только миграции Flyway в `collector/core/src/main/resources/db/migration`: версии V1-V5 и повторяемые `R__*` (комментарии к таблицам и витрины). Новая таблица добавляется миграцией через PR.

## Структура репозитория

```
GitHub_BigData2026/
├── pom.xml                   # Maven-агрегатор сборщика: core, github, gharchive, app
├── collector/                # Java 21
│   ├── core/                 # конфиг, HTTP и повторы, JDBC, миграции Flyway  [Стас]
│   ├── github/               # GraphQL и REST: выборка, README, коммиты        [Стас]
│   ├── gharchive/            # агрегаты GH Archive (ClickHouse)                [Стас]
│   ├── app/                  # запуск: collector.jar --source=...              [Стас]
│   ├── innovation-graph/     # отдельный Maven-проект: Innovation Graph        [Сергей]
│   └── worldbank/            # отдельный Maven-проект: World Bank              [Сергей]
├── analytics-java/           # задачи 1 и 3, результаты в results/             [Сергей]
├── analytics-py/
│   ├── ghdata/               # загрузка из БД в pandas, классификация          [Елисей]
│   ├── collectors/           # stars.py: история звёзд                         [Антон]
│   ├── notebooks/            # task5_classification.py                         [Елисей]
│   ├── quality/              # проверка эвристик has_* по полному дереву       [Стас]
│   ├── results/              # результаты задачи 5                             [Елисей]
│   └── tests/
├── sql/quality/              # проверки качества данных (отчёт docs/data/quality-2026-11.md)
├── docs/
│   ├── article/              # разделы статьи и numbers.sql
│   ├── data/                 # словарь данных, отчёт о качестве, CSV выборки, разметка задачи 5
│   ├── figures/              # графики и рисунки статьи
│   ├── architecture.md       # этот документ и рисунок architecture.svg
│   └── gharchive-limits.md   # ограничения и матрица валидности GH Archive
├── .github/                  # CI: workflows/checks.yml и scripts/
├── docker-compose.yml        # локальный PostgreSQL 16 и Flyway
├── .env.example              # токены и адрес БД
└── README.md
```

## Инфраструктура

- Локально: `docker compose up` поднимает PostgreSQL 16 и применяет миграции Flyway.
- Общей облачной БД нет. Данными обмениваемся через релизы GitHub: дампы `pg_dump -Fc` только с данными, с SHA-256 и командами восстановления в описании релиза. Публичные дампы без README и `raw`, полный дамп хранится у команды.
- Сборщик GitHub и GH Archive: `java -jar collector/app/target/collector.jar --source=<name>`, источники `github-repos`, `github-commits` и `gharchive`; `--resume` продолжает с чекпоинта. World Bank и Innovation Graph запускаются из своих модулей (`mvn -q compile exec:java`), история звёзд - `analytics-py/collectors/stars.py`.
- CI в GitHub Actions на каждый PR: `mvn verify` для четырёх Java-проектов (сборщик, World Bank, Innovation Graph, analytics-java) с интеграционными тестами на PostgreSQL в Testcontainers; `ruff` и `pytest` для Python на базе, мигрированной Flyway.
