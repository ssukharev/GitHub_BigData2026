"""Test loader contracts against the actual migrated PostgreSQL views."""

import os

import pandas as pd
import pytest
from sqlalchemy import create_engine, text

from ghdata import loaders


@pytest.fixture
def conn():
    url = os.getenv("TASK5_TEST_DATABASE_URL")
    if not url:
        pytest.skip("set TASK5_TEST_DATABASE_URL to an isolated migrated database")
    engine = create_engine(url)
    if not (engine.url.database or "").startswith("task5_review_"):
        pytest.fail("PostgreSQL checks require an isolated database named task5_review_*")
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                yield connection
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def test_postgres_repository_marts(conn):
    # Synthetic independent stratum; 4 released IDs but only 3 restored, plus a nonmember.
    # Do not mutate the seeded sample or data from any published repository.
    base_id = 900000000000100
    conn.execute(text("""
        INSERT INTO core.sample_population (month, population) VALUES ('2000-01-01', 1000);
        INSERT INTO core.sample_windows (window_from, window_to, month, repos, taken)
        VALUES ('2000-01-02T00:00Z', '2000-01-02T00:10Z', '2000-01-01', 4, 1000000);
        INSERT INTO core.sample_repositories (repo_id, month)
        SELECT :base_id + i, '2000-01-01' FROM generate_series(1, 4) AS i;
    """), {"base_id": base_id})
    conn.execute(text("""
        INSERT INTO core.repos
            (id, node_id, full_name, owner_type, created_at, stars, forks,
             is_fork, is_archived, stats_truncated, has_tests, has_ci, has_docker, license)
        SELECT :base_id + i, 'marts-' || i, 'marts-review/' || i, 'User',
               '2000-01-02T00:05Z', i * 10, 0, false, false,
               CASE i WHEN 1 THEN false WHEN 2 THEN true ELSE NULL END,
               CASE i WHEN 1 THEN true WHEN 2 THEN false ELSE NULL END,
               true, NULL,
               CASE i WHEN 1 THEN 'MIT' WHEN 2 THEN 'NOASSERTION' ELSE NULL END
        FROM (VALUES (1), (2), (3), (5)) ids(i);
        INSERT INTO core.repo_commits_weekly (repo_id, week, commits) VALUES
            (:base_id + 1, '1999-12-26', 999),
            (:base_id + 1, '2000-01-02', 0),
            (:base_id + 1, '2000-01-09', 3),
            (:base_id + 1, '2000-01-30', 4),
            (:base_id + 1, '2000-02-06', 0),
            (:base_id + 1, '2026-11-15', 999),
            (:base_id + 2, '2000-01-09', 8),
            (:base_id + 3, '2000-01-09', 9),
            (:base_id + 5, '2000-01-09', 999);
    """), {"base_id": base_id})

    snapshots = loaders.load_data_snapshots(conn).set_index("release")
    assert str(snapshots.loc["data-commits-2026-11-20", "collection_week"]) == "2026-11-15"
    assert pd.isna(snapshots.loc["data-repos-2026-11-19", "collection_week"])

    weighted = loaders.load_repos_weighted(conn)
    fixture_weighted = weighted[weighted["repo_id"] > base_id]
    assert fixture_weighted["repo_id"].tolist() == [base_id + 1, base_id + 2, base_id + 3]
    assert fixture_weighted["month_n"].tolist() == [4, 4, 4]
    assert fixture_weighted["month_population"].tolist() == [1000, 1000, 1000]
    assert fixture_weighted["weight"].tolist() == [250, 250, 250]

    yearly = loaders.load_repos_by_year(conn).set_index("year").loc[2000]
    assert yearly["sample_n"] == 3
    assert yearly["population_n"] == 750  # not the sum of a complete restore
    assert yearly["tests_known_n"] == 2
    assert yearly["tests_known_weight"] == 500
    assert yearly["tests_share"] == pytest.approx(0.5)
    assert yearly["ci_share"] == pytest.approx(1)
    assert pd.isna(yearly["docker_share"])
    assert yearly["license_recognized_share"] == pytest.approx(0.3333)
    assert yearly["sample_median_stars"] == 20

    monthly = loaders.load_repo_commits_monthly(conn)
    fixture_rows = monthly[monthly["repo_id"] > base_id]
    assert fixture_rows["repo_id"].tolist() == [base_id + 1, base_id + 1, base_id + 2, base_id + 3]
    assert fixture_rows["month"].astype(str).tolist() == [
        "2000-01-01", "2000-02-01", "2000-01-01", "2000-01-01"
    ]
    assert fixture_rows["commits"].tolist() == [7, 0, 8, 9]
    assert fixture_rows["observed_weeks"].tolist() == [3, 1, 1, 1]
    assert fixture_rows["active_weeks"].tolist() == [2, 0, 1, 1]
    assert not fixture_rows.iloc[0]["stats_truncated"]
    assert fixture_rows.iloc[2]["stats_truncated"]
    assert pd.isna(fixture_rows.iloc[3]["stats_truncated"])

    # Unknown flags must not silently enter the primary comparison.
    primary = loaders.load_repo_commits_monthly(conn, exclude_truncated=True)
    assert primary[primary["repo_id"] > base_id]["repo_id"].tolist() == [base_id + 1] * 2


def test_postgres_gh_archive_monthly_mart(conn):
    # Full January, incomplete February and outside the valid range in May 2025.
    conn.execute(text("""
        INSERT INTO core.gh_activity_hourly
            (ts_hour, event_type, is_bot, events, actors, commits)
        SELECT hour, 'PushEvent', false, 10, 2, 20
        FROM generate_series('2018-01-01T00:00Z'::timestamptz,
                             '2018-01-31T23:00Z'::timestamptz, interval '1 hour') AS hour;
        INSERT INTO core.gh_activity_hourly VALUES
            ('2018-02-01T00:00Z', 'PushEvent', false, 10, 2, 20);
        INSERT INTO core.gh_activity_monthly VALUES
            ('2018-01-01', 'PushEvent', false, 7440, 33, 22, 14880),
            ('2018-01-01', 'PushEvent', true, 11, 3, 2, 11),
            ('2018-01-01', 'CreateEvent:repository', false, 1, 1, 1, NULL),
            ('2018-02-01', 'PushEvent', false, 10, 2, 2, 20),
            ('2018-02-01', 'PushEvent', true, 1, 1, 1, 1),
            ('2025-05-01', 'PushEvent', false, 999, 99, 99, 999);
    """))

    full = loaders.load_gh_activity_monthly_valid(conn)
    rows = full[full["month"].astype(str).isin(["2018-01-01", "2018-02-01", "2025-05-01"])]
    assert len(rows) == 5
    assert rows["known_gap"].tolist() == [False, False, False, True, True]
    assert rows["hours_present"].tolist() == [744, 744, 744, 1, 1]
    assert pd.isna(rows.iloc[0]["commits"])
    assert rows.iloc[1]["actors"] == 33  # distinct monthly value, not sum of hourly actors
    assert rows.iloc[1]["repos"] == 22

    good = loaders.load_gh_activity_monthly_valid(conn, exclude_known_gaps=True)
    assert len(good) == 3
    assert good["is_bot"].sum() == 1
    nonbots = loaders.load_gh_activity_monthly_valid(conn, exclude_bots=True)
    assert len(nonbots) == 3
    assert nonbots["known_gap"].sum() == 1
    both = loaders.load_gh_activity_monthly_valid(conn, exclude_bots=True, exclude_known_gaps=True)
    assert len(both) == 2
    assert both["event_type"].tolist() == ["CreateEvent:repository", "PushEvent"]
