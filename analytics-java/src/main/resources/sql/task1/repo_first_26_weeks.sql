-- Compare repositories at an identical age: the first 26 full UTC Sunday-start weeks
-- AFTER the creation week. Imported history, creation week, non-Sunday rows, and the
-- partial collection week do not enter the window. Missing weeks are not zero weeks.
-- The primary statistics exclude truncated and unknown contributor statistics. The
-- sensitivity statistics include flagged truncated series, but not unknown series.
WITH cutoff AS (
    SELECT max(collection_week) AS collection_week
    FROM core.data_snapshots WHERE source = 'github-commits'
), sample AS (
    SELECT w.repo_id, extract(year FROM w.created_month)::int AS year,
           (r.created_at AT TIME ZONE 'UTC')::date
               - extract(dow FROM r.created_at AT TIME ZONE 'UTC')::int + 7 AS first_week,
           r.stats_truncated, cutoff.collection_week
    FROM marts.repos_weighted w
    JOIN core.repos r ON r.id = w.repo_id
    CROSS JOIN cutoff
), coverage AS (
    SELECT s.repo_id, s.year, s.stats_truncated, s.collection_week,
           coalesce(s.first_week + 182 <= s.collection_week, false) AS eligible,
           count(c.week) AS observed_weeks,
           sum(c.commits) AS commits,
           count(*) FILTER (WHERE c.commits > 0) AS active_weeks
    FROM sample s
    LEFT JOIN core.repo_commits_weekly c ON c.repo_id = s.repo_id
        AND s.first_week + 182 <= s.collection_week
        AND c.week >= s.first_week AND c.week < s.first_week + 182
        AND extract(dow FROM c.week) = 0
    GROUP BY s.repo_id, s.year, s.stats_truncated, s.collection_week, s.first_week
), classified AS (
    SELECT *, eligible AND observed_weeks = 26 AS complete
    FROM coverage
)
SELECT year, collection_week::text AS cutoff_week, 26 AS age_weeks,
       count(*) AS sample_n,
       count(*) FILTER (WHERE eligible) AS eligible_n,
       count(*) FILTER (WHERE complete) AS complete_n,
       count(*) FILTER (WHERE complete AND stats_truncated IS FALSE) AS primary_n,
       count(*) FILTER (WHERE complete AND stats_truncated IS TRUE) AS truncated_n,
       count(*) FILTER (WHERE complete AND stats_truncated IS NULL) AS unknown_stats_n,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY commits)
           FILTER (WHERE complete AND stats_truncated IS FALSE) AS median_commits,
       percentile_cont(0.25) WITHIN GROUP (ORDER BY commits)
           FILTER (WHERE complete AND stats_truncated IS FALSE) AS q1_commits,
       percentile_cont(0.75) WITHIN GROUP (ORDER BY commits)
           FILTER (WHERE complete AND stats_truncated IS FALSE) AS q3_commits,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY active_weeks)
           FILTER (WHERE complete AND stats_truncated IS FALSE) AS median_active_weeks,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY commits)
           FILTER (WHERE complete AND stats_truncated IS NOT NULL) AS median_commits_including_truncated,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY active_weeks)
           FILTER (WHERE complete AND stats_truncated IS NOT NULL) AS median_active_weeks_including_truncated
FROM classified
GROUP BY year, collection_week
ORDER BY year;
