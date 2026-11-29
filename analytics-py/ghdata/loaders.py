"""Выгрузка таблиц core и витрин marts в pandas DataFrame, сохранение разметки."""

from typing import Optional

import pandas as pd
from sqlalchemy import Connection, Engine, text

from ghdata.db import get_engine


def load_repos(
    engine: Optional[Engine] = None,
    exclude_forks: bool = False,
    exclude_archived: bool = False,
    limit: Optional[int] = None,
) -> pd.DataFrame:
    """Выгружает таблицу core.repos в DataFrame."""
    eng = engine or get_engine()
    conditions = []
    if exclude_forks:
        conditions.append("is_fork = FALSE")
    if exclude_archived:
        conditions.append("is_archived = FALSE")

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    limit_clause = f"LIMIT {int(limit)}" if limit is not None else ""

    query = f"""
        SELECT
            id, node_id, full_name, owner_type, description, homepage_url,
            created_at, pushed_at, language, license,
            stars, forks, watchers, open_issues, closed_issues,
            open_prs, merged_prs, closed_prs, releases_count,
            contributors_total, size_kb,
            is_fork, is_archived, is_template, is_mirror, is_empty,
            has_issues_enabled, has_tests, has_ci, has_docker, stats_truncated,
            topics, languages, archived_at, latest_release_at, collected_at
        FROM core.repos
        {where_clause}
        ORDER BY id
        {limit_clause}
    """
    return pd.read_sql_query(text(query), eng)


def load_readmes(engine: Optional[Engine] = None) -> pd.DataFrame:
    """Выгружает таблицу core.readmes."""
    eng = engine or get_engine()
    query = "SELECT repo_id, text AS readme_text, collected_at FROM core.readmes ORDER BY repo_id"
    return pd.read_sql_query(text(query), eng)


def load_repo_tree_entries(engine: Optional[Engine] = None) -> pd.DataFrame:
    """Выгружает структуру файлов верхнего уровня core.repo_tree_entries."""
    eng = engine or get_engine()
    query = "SELECT repo_id, path, type FROM core.repo_tree_entries ORDER BY repo_id, path"
    return pd.read_sql_query(text(query), eng)


def load_repos_for_classification(engine: Optional[Engine] = None) -> pd.DataFrame:
    """
    Выгружает объединённый датасет для Задачи 5:
    метаданные core.repos + текст README + агрегированный список путей из repo_tree_entries
    + существующие метки из core.repo_labels (приоритет у ручной разметки 'manual').
    """
    eng = engine or get_engine()
    query = """
        WITH tree_agg AS (
            SELECT
                repo_id,
                array_agg(path ORDER BY path) AS tree_paths,
                count(*) AS tree_entries_count
            FROM core.repo_tree_entries
            GROUP BY repo_id
        )
        SELECT
            r.id AS repo_id,
            r.full_name,
            r.owner_type,
            COALESCE(r.description, '') AS description,
            COALESCE(r.homepage_url, '') AS homepage_url,
            r.created_at,
            r.pushed_at,
            COALESCE(r.language, 'Unknown') AS language,
            COALESCE(r.license, 'None') AS license,
            r.stars,
            r.forks,
            COALESCE(r.watchers, 0) AS watchers,
            COALESCE(r.open_issues, 0) AS open_issues,
            COALESCE(r.closed_issues, 0) AS closed_issues,
            COALESCE(r.open_prs, 0) AS open_prs,
            COALESCE(r.merged_prs, 0) AS merged_prs,
            COALESCE(r.closed_prs, 0) AS closed_prs,
            COALESCE(r.releases_count, 0) AS releases_count,
            COALESCE(r.contributors_total, 0) AS contributors_total,
            COALESCE(r.size_kb, 0) AS size_kb,
            r.is_fork,
            r.is_archived,
            COALESCE(r.is_template, FALSE) AS is_template,
            COALESCE(r.is_empty, FALSE) AS is_empty,
            COALESCE(r.has_issues_enabled, TRUE) AS has_issues_enabled,
            COALESCE(r.has_tests, FALSE) AS has_tests,
            COALESCE(r.has_ci, FALSE) AS has_ci,
            COALESCE(r.has_docker, FALSE) AS has_docker,
            r.topics,
            r.languages,
            COALESCE(rm.text, '') AS readme_text,
            COALESCE(ta.tree_paths, '{}') AS tree_paths,
            COALESCE(ta.tree_entries_count, 0) AS tree_entries_count
        FROM core.repos r
        LEFT JOIN core.readmes rm ON rm.repo_id = r.id
        LEFT JOIN tree_agg ta ON ta.repo_id = r.id
        ORDER BY r.id
    """
    df = pd.read_sql_query(text(query), eng)

    # A missing table or failed query is an error, not an unlabelled data set.
    try:
        labels_df = load_repo_labels(eng)
    except Exception as exc:
        raise RuntimeError(f"Не удалось загрузить разметку из core.repo_labels: {exc}") from exc
    if not labels_df.empty:
        priority = {"manual": 0, "llm": 1, "heuristic": 2}
        labels_df = labels_df.assign(
            _prio=labels_df["source"].map(priority).fillna(9)
        ).sort_values("_prio", kind="stable").drop_duplicates("repo_id", keep="first")
        df = df.merge(
            labels_df[["repo_id", "type", "source", "labeled_by"]],
            on="repo_id",
            how="left",
            validate="one_to_one",
        )
    else:
        df["type"] = None
        df["source"] = None
        df["labeled_by"] = None

    return df


def load_repo_labels(engine: Optional[Engine] = None) -> pd.DataFrame:
    """Выгружает таблицу размеченных классов core.repo_labels."""
    eng = engine or get_engine()
    query = (
        "SELECT repo_id, type, source, labeled_by "
        "FROM core.repo_labels ORDER BY repo_id, source"
    )
    return pd.read_sql_query(text(query), eng)


def save_repo_labels(labels_df: pd.DataFrame, engine: Optional[Engine] = None) -> int:
    """
    Сохраняет или обновляет (UPSERT) разметку репозиториев в таблице core.repo_labels
    по составному ключу (repo_id, source).
    Ожидает колонки: repo_id, type, source ('manual' | 'llm' | 'heuristic'), labeled_by.
    Возвращает количество записанных строк.
    """
    required_cols = {"repo_id", "type", "source", "labeled_by"}
    missing = required_cols - set(labels_df.columns)
    if missing:
        raise ValueError(f"В DataFrame не хватает обязательных колонок: {missing}")

    if labels_df.empty:
        return 0

    eng = engine or get_engine()
    records = labels_df[["repo_id", "type", "source", "labeled_by"]].to_dict(orient="records")

    upsert_sql = text("""
        INSERT INTO core.repo_labels (repo_id, type, source, labeled_by)
        VALUES (:repo_id, :type, :source, :labeled_by)
        ON CONFLICT (repo_id, source) DO UPDATE SET
            type = EXCLUDED.type,
            labeled_by = EXCLUDED.labeled_by,
            labeled_at = now()
    """)

    with eng.begin() as conn:
        conn.execute(upsert_sql, records)

    return len(records)


def load_repo_commits_weekly(
    engine: Optional[Engine] = None,
    cutoff_date: Optional[str] = None,
) -> pd.DataFrame:
    """Выгружает еженедельные коммиты core.repo_commits_weekly (для Задачи 4)."""
    eng = engine or get_engine()
    where_clause = "WHERE week <= :cutoff" if cutoff_date else ""
    query = f"""
        SELECT repo_id, week, commits, contributors
        FROM core.repo_commits_weekly
        {where_clause}
        ORDER BY repo_id, week
    """
    params = {"cutoff": cutoff_date} if cutoff_date else {}
    return pd.read_sql_query(text(query), eng, params=params)


def load_star_history_daily(
    engine: Optional[Engine] = None,
    cutoff_date: Optional[str] = None,
) -> pd.DataFrame:
    """Выгружает дневную историю звёзд core.star_history_daily (для Задачи 4)."""
    eng = engine or get_engine()
    where_clause = "WHERE day <= :cutoff" if cutoff_date else ""
    query = f"""
        SELECT repo_id, day, new_stars
        FROM core.star_history_daily
        {where_clause}
        ORDER BY repo_id, day
    """
    params = {"cutoff": cutoff_date} if cutoff_date else {}
    return pd.read_sql_query(text(query), eng, params=params)


def load_gh_activity_hourly(
    engine: Optional[Engine] = None,
    exclude_bots: bool = False,
) -> pd.DataFrame:
    """Выгружает почасовую активность GH Archive (для Задачи 2)."""
    eng = engine or get_engine()
    where_clause = "WHERE is_bot = FALSE" if exclude_bots else ""
    query = f"""
        SELECT ts_hour, event_type, is_bot, events, actors, commits
        FROM core.gh_activity_hourly
        {where_clause}
        ORDER BY ts_hour, event_type, is_bot
    """
    return pd.read_sql_query(text(query), eng)


def load_gh_activity_monthly(
    engine: Optional[Engine] = None,
    exclude_bots: bool = False,
) -> pd.DataFrame:
    """Выгружает помесячную активность GH Archive (для Задач 1 и 2)."""
    eng = engine or get_engine()
    where_clause = "WHERE is_bot = FALSE" if exclude_bots else ""
    query = f"""
        SELECT month, event_type, is_bot, events, actors, repos, commits
        FROM core.gh_activity_monthly
        {where_clause}
        ORDER BY month, event_type, is_bot
    """
    return pd.read_sql_query(text(query), eng)


def load_data_snapshots(engine: Optional[Engine | Connection] = None) -> pd.DataFrame:
    """Выгружает метаданные снимков; collection_week — неполная неделя сбора."""
    eng = engine or get_engine()
    query = """
        SELECT
            release,
            source,
            collected_from,
            collected_to,
            collection_week,
            note
        FROM core.data_snapshots
        ORDER BY collected_to, release
    """
    return pd.read_sql_query(text(query), eng)


def load_repos_weighted(engine: Optional[Engine | Connection] = None) -> pd.DataFrame:
    """Выгружает точную выборку с приближёнными весами по месяцам создания."""
    eng = engine or get_engine()
    query = """
        SELECT
            repo_id,
            created_month,
            window_from,
            month_n,
            month_population,
            weight
        FROM marts.repos_weighted
        ORDER BY created_month, repo_id
    """
    return pd.read_sql_query(text(query), eng)


def load_repos_by_year(engine: Optional[Engine | Connection] = None) -> pd.DataFrame:
    """Выгружает когорты по годам создания и признаки HEAD на дату сбора."""
    eng = engine or get_engine()
    query = """
        SELECT
            year, sample_n, population_n,
            tests_known_n, tests_known_weight, tests_share,
            ci_known_n, ci_known_weight, ci_share,
            docker_known_n, docker_known_weight, docker_share,
            license_recognized_share, sample_median_stars
        FROM marts.repos_by_year
        ORDER BY year
    """
    return pd.read_sql_query(text(query), eng)


def load_repo_commits_monthly(
    engine: Optional[Engine | Connection] = None,
    exclude_truncated: bool = False,
) -> pd.DataFrame:
    """Выгружает коммиты по месяцу начала недели; отсутствующие недели не заполняются.

    По умолчанию сохраняет все флаги stats_truncated (включая NULL). При
    exclude_truncated=True оставляет только явно FALSE: неизвестная полнота не
    считается полной, а FALSE означает отсутствие признака обрезки, не её гарантию.
    """
    eng = engine or get_engine()
    where_clause = "WHERE stats_truncated IS FALSE" if exclude_truncated else ""
    query = f"""
        SELECT repo_id, month, commits, active_weeks, observed_weeks, stats_truncated
        FROM marts.repo_commits_monthly
        {where_clause}
        ORDER BY repo_id, month
    """
    return pd.read_sql_query(text(query), eng)


def load_gh_activity_monthly_valid(
    engine: Optional[Engine | Connection] = None,
    exclude_bots: bool = False,
    exclude_known_gaps: bool = False,
) -> pd.DataFrame:
    """Выгружает GH Archive за 2018-01..2025-04 с флагами покрытия.

    По умолчанию включает ботов и месяцы с known_gap; для основных сравнений
    абсолютных величин следует передать exclude_known_gaps=True. Пропуски не
    заполняются, actors и repos — отдельные месячные оценки, не суммы часов.
    """
    eng = engine or get_engine()
    conditions = []
    if exclude_bots:
        conditions.append("is_bot = FALSE")
    if exclude_known_gaps:
        conditions.append("known_gap = FALSE")

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    query = f"""
        SELECT
            month,
            event_type,
            is_bot,
            events,
            actors,
            repos,
            commits,
            hours_in_month,
            hours_present,
            hour_coverage,
            low_push_days,
            known_gap
        FROM marts.gh_activity_monthly_valid
        {where_clause}
        ORDER BY month, event_type, is_bot
    """
    return pd.read_sql_query(text(query), eng)
