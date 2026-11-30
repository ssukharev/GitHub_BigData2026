package ru.spbstu.ghanalytics.analytics;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import ru.spbstu.ghanalytics.analytics.task1.Task1RepoCohorts;
import tech.tablesaw.api.Table;

import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.SQLException;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class RepoCohortSqlQueriesTest {

    private DbConfig db;
    private Connection conn;

    @BeforeEach
    void setUp() throws SQLException {
        db = TestDatabase.start();
        conn = db.open();
        conn.setAutoCommit(false);
        try (var st = conn.createStatement()) {
            st.execute("""
                    DELETE FROM core.sample_repositories;
                    INSERT INTO core.sample_population VALUES ('2030-01-01', 100), ('2031-01-01', 100);
                    INSERT INTO core.sample_windows (window_from, window_to, month, repos, taken) VALUES
                        ('2030-01-01 00:00:00+00', '2030-01-31 23:59:59+00', '2030-01-01', 8, 1000001),
                        ('2031-01-01 00:00:00+00', '2031-01-31 23:59:59+00', '2031-01-01', 1, 1000002);
                    INSERT INTO core.sample_repositories VALUES
                        (900001, '2030-01-01'), (900002, '2030-01-01'), (900003, '2030-01-01'),
                        (900004, '2030-01-01'), (900005, '2030-01-01'), (900006, '2030-01-01'),
                        (900007, '2030-01-01'), (900009, '2031-01-01');
                    INSERT INTO core.repos (id, node_id, full_name, owner_type, created_at, stars, forks,
                        is_fork, is_archived, has_tests, has_ci, has_docker, license, stats_truncated)
                    SELECT i, 'node-' || i, 'fixture/repo-' || i, 'User',
                        CASE WHEN i = 900009 THEN '2031-01-01 00:00+00'::timestamptz
                             ELSE '2030-01-06 01:00+00'::timestamptz END,
                        10, 0, false, i = 900007,
                        CASE WHEN i = 900001 THEN true WHEN i = 900002 THEN false END,
                        NULL, NULL, NULL,
                        CASE WHEN i = 900003 THEN true WHEN i = 900004 THEN NULL ELSE false END
                    FROM generate_series(900001, 900009) AS i;
                    INSERT INTO core.data_snapshots (release, source, collected_from, collected_to, collection_week)
                    VALUES ('unit-fixture', 'github-commits', '2030-07-14 00:00+00', '2030-07-14 00:00+00', '2030-07-14');
                    INSERT INTO core.repo_commits_weekly (repo_id, week, commits)
                    SELECT i, '2030-01-13'::date + 7 * n,
                        CASE WHEN i = 900001 THEN 1 WHEN i = 900002 THEN 0 ELSE 10 END
                    FROM generate_series(900001, 900008) AS i
                    CROSS JOIN generate_series(0, 25) AS n
                    WHERE i IN (900001, 900002, 900003, 900004, 900008)
                       OR (i = 900005 AND n < 25);
                    INSERT INTO core.repo_commits_weekly (repo_id, week, commits) VALUES
                        (900001, '2029-12-30', 999), (900001, '2030-01-06', 999),
                        (900001, '2030-01-14', 999), (900001, '2030-07-14', 999),
                        (900005, '2030-01-14', 999);
                    SET LOCAL TIME ZONE 'America/Los_Angeles';
                    """);
        }
    }

    @AfterEach
    void tearDown() throws SQLException {
        if (conn != null) {
            conn.rollback();
            conn.close();
        }
    }

    @Test
    void fixedAgeUsesOnlyCompleteSundayWeeksAndSeparatesTruncatedAndUnknown() throws SQLException {
        Table t = Sql.table(conn, "task1/repo_first_26_weeks");
        assertEquals(2, t.rowCount());
        assertEquals(7, t.longColumn("sample_n").get(0)); // includes archived, excludes nonmember
        assertEquals(7, t.longColumn("eligible_n").get(0));
        assertEquals(4, t.longColumn("complete_n").get(0));
        assertEquals(2, t.longColumn("primary_n").get(0));
        assertEquals(1, t.longColumn("truncated_n").get(0));
        assertEquals(1, t.longColumn("unknown_stats_n").get(0));
        assertEquals(13.0, t.doubleColumn("median_commits").get(0)); // 0 and 26
        assertEquals(13.0, t.doubleColumn("median_active_weeks").get(0));
        assertEquals(26.0, t.doubleColumn("median_commits_including_truncated").get(0));
        assertEquals(2, t.longColumn("leading_zero_n").get(0)); // no-history and trailing gap remain excluded
        assertEquals(13.0, t.doubleColumn("median_commits_leading_zero").get(0));
        assertEquals(0, t.longColumn("eligible_n").get(1)); // too young / after cutoff
        assertEquals(0, t.longColumn("leading_zero_n").get(1));
        assertTrue(t.doubleColumn("median_commits").isMissing(1));
        assertTrue(t.doubleColumn("median_commits_leading_zero").isMissing(1));
    }

    @Test
    void sensitivityFillsOnlyLeadingWeeksBeforeActualSundayHistory() throws SQLException {
        try (var st = conn.createStatement()) {
            st.execute("""
                    UPDATE core.data_snapshots SET collected_from = '2030-08-04 00:00+00',
                        collected_to = '2030-08-04 00:00+00', collection_week = '2030-08-04'
                    WHERE release = 'unit-fixture';
                    INSERT INTO core.sample_repositories
                    SELECT i, '2030-01-01'::date FROM generate_series(900010, 900013) AS i;
                    INSERT INTO core.repos (id, node_id, full_name, owner_type, created_at, stars, forks,
                        is_fork, is_archived, stats_truncated)
                    SELECT i, 'node-' || i, 'fixture/repo-' || i, 'User', '2030-01-06 01:00+00',
                        10, 0, false, false, false
                    FROM generate_series(900010, 900013) AS i;
                    -- The first two missing weeks are strictly before the first observed Sunday.
                    INSERT INTO core.repo_commits_weekly (repo_id, week, commits)
                    SELECT 900007, '2030-01-13'::date + 7 * n, 2
                    FROM generate_series(2, 25) AS n;
                    -- Non-Sunday rows cannot establish the start of the weekly series.
                    INSERT INTO core.repo_commits_weekly (repo_id, week, commits) VALUES
                        (900007, '2030-01-14', 999),
                        (900010, '2030-07-21', 1), -- first Sunday after the 26-week window
                        (900012, '2030-08-04', 1), -- only partial/later weeks: no full observed history
                        (900012, '2030-08-11', 1),
                        (900013, '2029-12-30', 1); -- already observed before creation
                    INSERT INTO core.repo_commits_weekly (repo_id, week, commits)
                    SELECT i, '2030-01-13'::date + 7 * n, 10
                    FROM generate_series(900011, 900013, 2) AS i
                    CROSS JOIN generate_series(2, 25) AS n
                    WHERE i = 900013 OR n <> 15; -- an internal hole in 900011
                    """);
        }
        Table t = Sql.table(conn, "task1/repo_first_26_weeks");
        assertEquals(11, t.longColumn("sample_n").get(0));
        assertEquals(2, t.longColumn("primary_n").get(0));
        assertEquals(4, t.longColumn("leading_zero_n").get(0));
        // Equal-age totals: 0 (late start), 0, 26, 48; active weeks: 0, 0, 24, 26.
        assertEquals(13.0, t.doubleColumn("median_commits_leading_zero").get(0));
        assertEquals(12.0, t.doubleColumn("median_active_weeks_leading_zero").get(0));
    }

    @Test
    void featuresUseKnownDenominatorsAndDetectAnIncompleteRestore() throws SQLException {
        Table t = Sql.table(conn, "task1/repos_by_year");
        assertEquals(7, t.longColumn("expected_sample_n").get(0));
        assertEquals(7, t.longColumn("sample_n").get(0));
        assertEquals(2, t.longColumn("tests_known_n").get(0));
        assertEquals(0.5, t.doubleColumn("tests_share").get(0), 1e-9);
        assertTrue(t.doubleColumn("docker_share").isMissing(0));
        try (var st = conn.createStatement()) {
            st.execute("DELETE FROM core.repos WHERE id = 900009");
        }
        t = Sql.table(conn, "task1/repos_by_year");
        assertEquals(1, t.longColumn("expected_sample_n").get(1));
        assertEquals(0, t.longColumn("sample_n").get(1));
    }

    @Test
    void missingMetadataNeverInfersCutoffFromRows() throws SQLException {
        try (var st = conn.createStatement()) {
            st.execute("DELETE FROM core.data_snapshots WHERE source = 'github-commits'");
        }
        Table t = Sql.table(conn, "task1/repo_first_26_weeks");
        assertTrue(t.stringColumn("cutoff_week").isMissing(0));
        assertEquals(0, t.longColumn("eligible_n").get(0));
        assertEquals(0, t.longColumn("leading_zero_n").get(0));
        assertTrue(t.doubleColumn("median_commits").isMissing(0));
        assertTrue(t.doubleColumn("median_commits_leading_zero").isMissing(0));
    }

    @Test
    void incompletePublicSnapshotCannotProduceResults(@TempDir Path temp) throws SQLException {
        // Only one test JVM ever uses this migrated container, but the fixture is not committed.
        // A second connection sees the pristine migration, not the synthetic rows.
        assertThrows(IllegalStateException.class, () -> Task1RepoCohorts.run(db, temp.resolve("out"), temp.resolve("figures")));
        assertTrue(Files.notExists(temp.resolve("out")));
    }
}
