-- docs/article/numbers.sql: the numbers of the article sections 2 "Данные и источники" (data_sources.md),
-- 3 "Архитектура и сбор данных" (architecture.md) and 9 "Ограничения данных" (limitations.md).
-- Each query is tagged with the place of the text it feeds: [Табл. 1], [2.2], [9.1] and so on.
-- Numbers from external sources, the heuristic reference check and task analyses are documented in
-- the cited sources and the corresponding scripts/CSV files rather than recalculated here.
--
-- Run on a database migrated to V5 with the public releases restored (README section "Data without
-- collecting"): data-repos-2026-11-19, data-commits-2026-11-20 (including repo-contributor-stats.csv
-- applied to core.repos as described in the release), data-gharchive-2026-11-17.
-- Load Innovation Graph and World Bank separately for their row counts; the original run journal and
-- README text are not in the public releases. See the source versions in data_sources.md.
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f docs/article/numbers.sql
-- Queries marked [full dump] need core.readmes, which the public dump does not carry (#55); on the
-- public dump the text counts and median cannot reproduce the article.

BEGIN READ ONLY;
SET LOCAL TIME ZONE 'UTC';

-- [Табл. 1, 2.1] when each published release was collected
SELECT release, source, collected_from, collected_to, collection_week
FROM core.data_snapshots
ORDER BY collected_from;

-- [Табл. 1, 2.1] volume of each table behind the releases
SELECT 'core.repos' AS table_name, count(*) AS rows FROM core.repos
UNION ALL SELECT 'core.repo_tree_entries', count(*) FROM core.repo_tree_entries
UNION ALL SELECT 'core.repo_commits_weekly', count(*) FROM core.repo_commits_weekly
UNION ALL SELECT 'core.gh_activity_hourly', count(*) FROM core.gh_activity_hourly
UNION ALL SELECT 'core.gh_activity_monthly', count(*) FROM core.gh_activity_monthly;

-- [Табл. 1] Innovation Graph and World Bank, loaded by their modules (not in the releases)
SELECT 'core.innovation_graph' AS table_name, count(*) AS rows, count(DISTINCT country_code) AS economies,
       min(year * 10 + quarter) AS first_quarter, max(year * 10 + quarter) AS last_quarter
FROM core.innovation_graph
UNION ALL
SELECT 'core.population', count(*), count(DISTINCT country_code), min(year), max(year)
FROM core.population;

SELECT count(*) AS topic_rows FROM core.innovation_graph_topics;

-- [Табл. 1, collectors' database] actual local run timestamps and the pinned Innovation Graph ref.
-- A bibliographic access date is not a run timestamp. The World Bank response metadata lastupdated
-- is not recorded by the loader; see the separately verified source metadata in data_sources.md.
SELECT source, started_at, finished_at, status, params ->> 'ref' AS innovation_graph_ref
FROM core.collection_runs
WHERE source IN ('innovation_graph', 'worldbank')
ORDER BY started_at;

-- [2.2] the sample: size, years of creation, strata
SELECT count(*)                                AS sample_n,
       min(r.created_at)                       AS first_created,
       max(r.created_at)                       AS last_created,
       count(DISTINCT w.created_month)         AS months,
       count(*) FILTER (WHERE r.is_archived)   AS archived
FROM marts.repos_weighted w
JOIN core.repos r ON r.id = w.repo_id;

-- [2.2] repositories per month and per year
SELECT min(n) AS month_min, max(n) AS month_max, round(avg(n), 1) AS month_avg
FROM (SELECT created_month, count(*) AS n FROM marts.repos_weighted GROUP BY 1) m;

SELECT extract(year FROM created_month)::int AS year, count(*) AS n
FROM marts.repos_weighted
GROUP BY 1
ORDER BY 1;

-- [2.2] rows of core.repos outside the sample (pilots and the January 2024 test set)
SELECT count(*) AS outside_sample_n,
       count(*) FILTER (WHERE r.created_at >= '2024-01-01' AND r.created_at < '2024-02-01') AS january_2024
FROM core.repos r
WHERE NOT EXISTS (SELECT 1 FROM core.sample_repositories s WHERE s.repo_id = r.id);

-- [2.2] the windows of the sample
SELECT count(*)                                  AS windows,
       count(*) FILTER (WHERE repos = 0)         AS empty_windows,
       max(repos)                                AS max_repos_in_window,
       round(avg(repos), 1)                      AS avg_repos_in_window
FROM core.sample_windows;

SELECT min(n) AS windows_per_month_min, max(n) AS windows_per_month_max, round(avg(n), 1) AS windows_per_month_avg
FROM (SELECT month, count(*) AS n FROM core.sample_windows GROUP BY 1) m;

-- [2.2] population of the strata and the weights
SELECT sum(population) AS population, min(population) AS month_min, max(population) AS month_max
FROM core.sample_population;

SELECT round(min(weight), 1) AS weight_min, round(max(weight), 1) AS weight_max, round(sum(weight)) AS weight_sum
FROM marts.repos_weighted;

-- [2.3] owners and missing metadata in the sample
SELECT round(100.0 * count(*) FILTER (WHERE r.owner_type = 'Organization') / count(*), 1) AS organization_pct,
       round(100.0 * count(*) FILTER (WHERE r.language IS NULL) / count(*), 1)             AS no_language_pct,
       round(100.0 * count(*) FILTER (WHERE r.license IS NULL) / count(*), 1)              AS no_license_pct,
       round(100.0 * count(*) FILTER (WHERE r.license = 'NOASSERTION') / count(*), 1)      AS noassertion_pct,
       count(*) FILTER (WHERE r.has_tests IS NULL)                                         AS flags_unknown
FROM marts.repos_weighted w
JOIN core.repos r ON r.id = w.repo_id;

-- [2.3] has_* in the sample: unweighted and weighted shares over known values
SELECT round(100.0 * count(*) FILTER (WHERE r.has_tests) / count(r.has_tests), 1)  AS tests_pct,
       round(100.0 * count(*) FILTER (WHERE r.has_ci) / count(r.has_ci), 1)        AS ci_pct,
       round(100.0 * count(*) FILTER (WHERE r.has_docker) / count(r.has_docker), 1) AS docker_pct,
       round(100 * sum(w.weight) FILTER (WHERE r.has_tests)
             / sum(w.weight) FILTER (WHERE r.has_tests IS NOT NULL), 1)             AS tests_weighted_pct,
       round(100 * sum(w.weight) FILTER (WHERE r.has_ci)
             / sum(w.weight) FILTER (WHERE r.has_ci IS NOT NULL), 1)                AS ci_weighted_pct,
       round(100 * sum(w.weight) FILTER (WHERE r.has_docker)
             / sum(w.weight) FILTER (WHERE r.has_docker IS NOT NULL), 1)            AS docker_weighted_pct
FROM marts.repos_weighted w
JOIN core.repos r ON r.id = w.repo_id;

-- [2.3, full dump] README of the sample: present, absent (NULL text), median length
SELECT count(m.repo_id)                                                    AS checked,
       count(m.text)                                                       AS with_readme,
       count(*) FILTER (WHERE m.repo_id IS NOT NULL AND m.text IS NULL)    AS without_readme,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY length(m.text))         AS median_chars
FROM marts.repos_weighted w
LEFT JOIN core.readmes m ON m.repo_id = w.repo_id;

-- [2.4] weekly commits of the sample: series, empty answers, truncated statistics
WITH s AS (
    SELECT w.repo_id, r.stats_truncated, r.created_at,
           (SELECT count(*) FROM core.repo_commits_weekly c WHERE c.repo_id = w.repo_id) AS weeks,
           (SELECT coalesce(sum(commits), 0) FROM core.repo_commits_weekly c WHERE c.repo_id = w.repo_id) AS commits
    FROM marts.repos_weighted w
    JOIN core.repos r ON r.id = w.repo_id
)
SELECT count(*) FILTER (WHERE weeks > 0)                                    AS with_series,
       count(*) FILTER (WHERE weeks = 0)                                    AS without_rows,
       count(*) FILTER (WHERE stats_truncated)                              AS truncated,
       round(100.0 * count(*) FILTER (WHERE stats_truncated) / count(*), 2) AS truncated_pct,
       round(100.0 * sum(commits) FILTER (WHERE stats_truncated) / sum(commits), 1) AS truncated_commits_pct,
       sum(weeks)                                                           AS week_rows
FROM s;

-- [2.4] history before the week of creation in the sample (possibly inherited/imported history)
SELECT count(DISTINCT c.repo_id) AS repos,
       count(*)                  AS weeks,
       sum(c.commits)            AS commits,
       round(100.0 * sum(c.commits) / (SELECT sum(c2.commits)
                                       FROM core.repo_commits_weekly c2
                                       JOIN marts.repos_weighted w2 ON w2.repo_id = c2.repo_id), 1) AS commits_pct
FROM core.repo_commits_weekly c
JOIN marts.repos_weighted w ON w.repo_id = c.repo_id
JOIN core.repos r ON r.id = c.repo_id
WHERE c.week <= (r.created_at AT TIME ZONE 'UTC')::date - 7;

-- [2.4] the partial week of collection against the week before
SELECT week, count(*) AS repos, sum(commits) AS commits
FROM core.repo_commits_weekly
WHERE week >= (SELECT max(collection_week) - 7 FROM core.data_snapshots WHERE source = 'github-commits')
GROUP BY week
ORDER BY week;

-- [Табл. 1, 2.4] GH Archive: loaded period, hours of the grid, missing hours in the comparable period
SELECT min(ts_hour) AS first_hour, max(ts_hour) AS last_hour, count(DISTINCT ts_hour) AS hours,
       count(DISTINCT date_trunc('month', ts_hour)) AS months
FROM core.gh_activity_hourly;

SELECT 64248 - count(DISTINCT ts_hour) AS missing_hours_2018_01_2025_04,  -- 64248 = hours of 2018-01..2025-04
       round(100.0 * (64248 - count(DISTINCT ts_hour)) / 64248, 2) AS missing_pct
FROM core.gh_activity_hourly
WHERE ts_hour >= '2018-01-01' AND ts_hour < '2025-05-01';

-- [2.4] months flagged known_gap in the comparable period
SELECT DISTINCT month, hour_coverage, low_push_days
FROM marts.gh_activity_monthly_valid
WHERE known_gap
ORDER BY month;

-- [3.3] events of the loaded GH Archive months, without CreateEvent:repository (a subset of CreateEvent)
SELECT round(sum(events) / 1e9, 1) AS events_bn
FROM core.gh_activity_monthly
WHERE event_type <> 'CreateEvent:repository';

-- [Табл. 2, разд. 3.6, collectors' database] cost of the runs behind the releases. core.collection_runs is
-- not in the public dumps, so this query needs the database the collectors wrote to.
SELECT id, source, status,
       round(extract(epoch FROM finished_at - started_at) / 3600, 2) AS hours,
       params ->> 'seed'                                     AS seed,
       params ->> 'limit'                                    AS run_limit,
       (params ->> 'resume')::boolean                        AS resume,
       stats ->> 'graphql_requests'                          AS graphql_requests,
       stats ->> 'rest_requests'                             AS rest_requests,
       stats ->> 'rate_limit_wait_s'                         AS rate_limit_wait_s,
       stats ->> 'clickhouse_queries'                        AS clickhouse_queries,
       round((stats ->> 'rows_read')::numeric / 1e9, 1)      AS rows_read_bn
FROM core.collection_runs
WHERE id IN (4, 5, 10, 12, 19, 28, 29)
ORDER BY id;

-- [2.4, 9.1] pooled share of [bot] among PushEvent: ratio of event sums by year, not an average
-- of monthly shares. Includes observed counts in flagged months (2025: January-April only).
SELECT extract(year FROM month)::int AS year,
       round(100.0 * sum(events) FILTER (WHERE is_bot) / sum(events), 1) AS pooled_bot_push_pct
FROM core.gh_activity_monthly
WHERE event_type = 'PushEvent' AND month < '2025-05-01'
GROUP BY 1
ORDER BY 1;

-- [2.4, 9.1] task 1 instead averages the monthly shares (2025: January-April).
SELECT round(avg(bot_push_pct), 1) AS mean_monthly_bot_push_pct
FROM (
    SELECT month, 100.0 * sum(events) FILTER (WHERE is_bot) / NULLIF(sum(events), 0) AS bot_push_pct
    FROM marts.gh_activity_monthly_valid
    WHERE event_type = 'PushEvent'
      AND month >= '2025-01-01' AND month < '2025-05-01'
      AND NOT known_gap
    GROUP BY month
    HAVING count(DISTINCT is_bot) = 2
) m;

-- [Табл. 3, 9.1] the star threshold on the date of collection: population and median stars by year of creation
SELECT extract(year FROM month)::int AS year, sum(population) AS population
FROM core.sample_population
GROUP BY 1
ORDER BY 1;

SELECT extract(year FROM r.created_at)::int AS year,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY r.stars) AS median_stars
FROM marts.repos_weighted w
JOIN core.repos r ON r.id = w.repo_id
GROUP BY 1
ORDER BY 1;

-- [Табл. 3, 9.1] repositories created in the GH Archive feed, January-April of each year (all accounts)
SELECT extract(year FROM month)::int AS year, round(sum(events) / 1e6, 2) AS new_repos_jan_apr_mln
FROM core.gh_activity_monthly
WHERE event_type = 'CreateEvent:repository' AND extract(month FROM month) <= 4 AND month < '2025-05-01'
GROUP BY 1
ORDER BY 1;

-- [Табл. 3, 9.1] issues switched off in the sample: their issue counters must be 0
SELECT count(*) FILTER (WHERE NOT r.has_issues_enabled) AS issues_off,
       count(*) FILTER (WHERE NOT r.has_issues_enabled
                          AND coalesce(r.open_issues, 0) + coalesce(r.closed_issues, 0) > 0) AS issues_off_with_counts
FROM marts.repos_weighted w
JOIN core.repos r ON r.id = w.repo_id;

-- [Табл. 3, 9.1] sample repositories with stored file tree entries
SELECT count(DISTINCT t.repo_id) AS repos_with_tree
FROM core.repo_tree_entries t
JOIN marts.repos_weighted w ON w.repo_id = t.repo_id;

-- The task 1 cohort coverage/leading-zero sensitivity is reproduced by
-- analytics-java/src/main/resources/sql/task1/repo_first_26_weeks.sql and its output CSV.

COMMIT;
