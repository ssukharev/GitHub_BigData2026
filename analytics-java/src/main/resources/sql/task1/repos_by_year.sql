-- The exact published sample, including a check for incomplete restores. The view contains
-- approximate weighted shares of present-day flags, not historical quality measurements.
WITH expected AS (
    SELECT extract(year FROM month)::int AS year, count(*) AS expected_sample_n
    FROM core.sample_repositories
    GROUP BY 1
)
SELECT e.year, e.expected_sample_n, coalesce(y.sample_n, 0) AS sample_n,
       y.population_n, y.tests_known_n, y.tests_known_weight::double precision,
       y.tests_share::double precision, y.ci_known_n, y.ci_known_weight::double precision,
       y.ci_share::double precision, y.docker_known_n, y.docker_known_weight::double precision,
       y.docker_share::double precision, y.license_recognized_share::double precision,
       y.sample_median_stars
FROM expected e
LEFT JOIN marts.repos_by_year y USING (year)
ORDER BY e.year;
