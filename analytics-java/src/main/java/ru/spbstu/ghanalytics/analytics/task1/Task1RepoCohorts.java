package ru.spbstu.ghanalytics.analytics.task1;

import org.knowm.xchart.XYChart;
import org.knowm.xchart.style.markers.SeriesMarkers;
import ru.spbstu.ghanalytics.analytics.Charts;
import ru.spbstu.ghanalytics.analytics.DbConfig;
import ru.spbstu.ghanalytics.analytics.Sql;
import tech.tablesaw.api.Table;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Arrays;

/** Task 1: present-day structural proxies by creation cohort and activity at the same age. */
public final class Task1RepoCohorts {

    private Task1RepoCohorts() {
    }

    public static void run(DbConfig db, Path out, Path figures) throws SQLException, IOException {
        Table features;
        Table activity;
        try (Connection conn = db.open()) {
            conn.setReadOnly(true);
            conn.setTransactionIsolation(Connection.TRANSACTION_REPEATABLE_READ);
            conn.setAutoCommit(false);
            features = Sql.table(conn, "task1/repos_by_year");
            activity = Sql.table(conn, "task1/repo_first_26_weeks");
            conn.commit();
        }
        validate(features, activity);
        Files.createDirectories(out);
        features.write().csv(out.resolve("repos_by_creation_year.csv").toFile());
        activity.write().csv(out.resolve("repo_first_26_weeks.csv").toFile());

        XYChart flags = Charts.lines("Признаки HEAD по году создания репозитория", "Год создания", "% репозиториев");
        series(flags, features, "tests_share", "Тесты", 0, 100);
        series(flags, features, "ci_share", "CI", 1, 100);
        series(flags, features, "docker_share", "Docker", 2, 100);
        series(flags, features, "license_recognized_share", "Лицензия распознана", 3, 100);
        flags.getStyler().setYAxisMin(0.0).setYAxisMax(100.0);
        Charts.save(flags, figures, "task1_repo_features_by_year");

        XYChart commits = Charts.lines("Коммиты за первые 26 полных недель", "Год создания", "Коммитов на репозиторий");
        series(commits, activity, "median_commits", "Медиана", 0, 1);
        series(commits, activity, "q1_commits", "25-й процентиль", 1, 1);
        series(commits, activity, "q3_commits", "75-й процентиль", 2, 1);
        commits.getStyler().setYAxisMin(0.0);
        Charts.save(commits, figures, "task1_repo_first_26_weeks");

        XYChart coverage = Charts.lines("Охват истории первых 26 полных недель", "Год создания", "% выборки года");
        share(coverage, activity, "eligible_n", "Возраст достаточен", 2);
        share(coverage, activity, "complete_n", "Все 26 недель", 1);
        share(coverage, activity, "primary_n", "Основной анализ", 0);
        coverage.getStyler().setYAxisMin(0.0).setYAxisMax(100.0);
        Charts.save(coverage, figures, "task1_repo_history_coverage");

        System.out.println(features.print());
        System.out.println(activity.print());
    }

    static void validate(Table features, Table activity) {
        if (features.isEmpty() || activity.isEmpty()) {
            throw new IllegalStateException("No sample data: restore the published github-repos snapshot");
        }
        if (features.stream().anyMatch(r -> r.getLong("sample_n") != r.getLong("expected_sample_n"))) {
            throw new IllegalStateException("The released repository sample is incomplete; restore the full public snapshot");
        }
        if (activity.stringColumn("cutoff_week").isMissing(0)) {
            throw new IllegalStateException("Missing github-commits collection week in core.data_snapshots");
        }
        if (activity.stream().noneMatch(r -> r.getLong("primary_n") > 0)) {
            throw new IllegalStateException("No complete non-truncated 26-week histories; restore weekly commits and contributor stats");
        }
    }

    private static void series(XYChart chart, Table data, String column, String label, int slot, double scale) {
        double[] y = data.doubleColumn(column).asDoubleArray();
        for (int i = 0; i < y.length; i++) {
            y[i] *= scale;
        }
        addSeries(chart, data, y, label, slot);
    }

    private static void share(XYChart chart, Table data, String column, String label, int slot) {
        double[] y = data.stream().mapToDouble(r -> 100.0 * r.getLong(column) / r.getLong("sample_n")).toArray();
        addSeries(chart, data, y, label, slot);
    }

    private static void addSeries(XYChart chart, Table data, double[] y, String label, int slot) {
        if (Arrays.stream(y).noneMatch(Double::isFinite)) {
            return;
        }
        double[] x = data.stream().mapToDouble(r -> r.getInt("year")).toArray();
        Charts.line(chart, label, x, y, slot).setMarker(SeriesMarkers.CIRCLE).setMarkerColor(Charts.SERIES[slot]);
        chart.getStyler().setMarkerSize(5);
        chart.getStyler().setXAxisDecimalPattern("0");
    }
}
