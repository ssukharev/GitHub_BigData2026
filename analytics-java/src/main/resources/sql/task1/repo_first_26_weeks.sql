-- Compare repositories at an identical age: the first 26 full UTC Sunday-start weeks
-- AFTER the creation week. Imported history, creation week, non-Sunday rows, and the
-- partial collection week do not enter the window. Missing weeks are not zero weeks.
-- The primary statistics exclude truncated and unknown contributor statistics.
-- One sensitivity includes flagged truncated series, but not unknown series. Another
-- treats only weeks before the first observed Sunday as zero, for non-truncated series
-- with actual observations before the cutoff. No internal or trailing gaps are imputed.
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
    SELECT s.repo_id, s.year, s.stats_truncated, s.collection_week, s.first_week,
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
    -- Since (repo_id, week) is unique and the observed rows are Sundays, matching
    -- the number of Sundays on/after the earliest observation rules out holes.
    -- The interval may consist entirely of leading weeks if the first observation
    -- comes after it but strictly before the partial collection week.
    SELECT c.*, eligible AND observed_weeks = 26 AS complete,
           eligible AND h.first_observed_week IS NOT NULL
               AND observed_weeks = 26 - least(26, greatest(0, (h.first_observed_week - c.first_week) / 7))
               AS complete_with_leading_zero
    FROM coverage c
    LEFT JOIN LATERAL (
        SELECT w.week AS first_observed_week
        FROM core.repo_commits_weekly w
        WHERE w.repo_id = c.repo_id AND w.week < c.collection_week
            AND extract(dow FROM w.week) = 0
        ORDER BY w.week
        LIMIT 1
    ) h ON true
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
           FILTER (WHERE complete AND stats_truncated IS NOT NULL) AS median_active_weeks_including_truncated,
       count(*) FILTER (WHERE complete_with_leading_zero AND stats_truncated IS FALSE) AS leading_zero_n,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY coalesce(commits, 0))
           FILTER (WHERE complete_with_leading_zero AND stats_truncated IS FALSE) AS median_commits_leading_zero,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY active_weeks)
           FILTER (WHERE complete_with_leading_zero AND stats_truncated IS FALSE) AS median_active_weeks_leading_zero
FROM classified
GROUP BY year, collection_week
ORDER BY year;
