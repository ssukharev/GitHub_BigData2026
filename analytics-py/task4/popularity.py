"""Воспроизводимый краткосрочный
прогноз новых звёзд репозиториев.
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

REPO_ROOT = Path(__file__).resolve().parents[2]
INPUT = REPO_ROOT / "analytics-py" / "results" / "task4_star_weeks.csv"
OUTPUT = REPO_ROOT / "analytics-py" / "results" / "task4"
FIGURES = REPO_ROOT / "docs" / "figures"

TEST_ORIGIN = pd.Timestamp("2026-10-25")
TRAIN_ORIGINS = pd.to_datetime(
    [
        "2026-09-27",
        "2026-10-04",
        "2026-10-11",
        "2026-10-18",
    ]
)
HORIZON_WEEKS = 4


def load_data():
    """Загрузить недельную выгрузку и проверить ключи."""
    df = pd.read_csv(INPUT, encoding="utf-8-sig")

    required = {
        "repo_id",
        "full_name",
        "created_at",
        "week",
        "stars",
        "commits",
    }
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"В CSV отсутствуют столбцы: {sorted(missing)}")

    df["week"] = pd.to_datetime(df["week"])
    df["created_at"] = pd.to_datetime(df["created_at"], utc=True)
    df["stars"] = pd.to_numeric(df["stars"], errors="coerce")
    df["commits"] = pd.to_numeric(df["commits"], errors="coerce")

    if df[["stars", "commits"]].isna().any().any():
        raise ValueError("В stars или commits найдены пропуски")

    if (df[["stars", "commits"]] < 0).any().any():
        raise ValueError("Найдены отрицательные значения stars или commits")

    duplicate_count = df.duplicated(["repo_id", "week"]).sum()
    if duplicate_count:
        raise ValueError(
            f"Найдены дубли ключа (repo_id, week): {duplicate_count}"
        )

    return df


def make_features(df, cutoff):
    """Построить признаки и цель для одной даты происхождения прогноза."""
    history_start = cutoff - pd.Timedelta(weeks=11)
    target_weeks = [
        cutoff + pd.Timedelta(weeks=i)
        for i in range(1, HORIZON_WEEKS + 1)
    ]

    history = df[df["week"].between(history_start, cutoff)].copy()
    target = df[df["week"].isin(target_weeks)].copy()

    target_counts = target.groupby("repo_id")["week"].nunique()
    complete_repos = target_counts[
        target_counts == HORIZON_WEEKS
    ].index

    history = history[history["repo_id"].isin(complete_repos)]
    target = target[target["repo_id"].isin(complete_repos)]

    grouped = history.groupby("repo_id")

    features = grouped.agg(
        stars_last_4w=(
            "stars",
            lambda values: values[
                history.loc[values.index, "week"]
                >= cutoff - pd.Timedelta(weeks=3)
            ].sum(),
        ),
        stars_last_12w=("stars", "sum"),
        stars_active_weeks_12w=("stars", lambda values: (values > 0).sum()),
        commits_last_4w=(
            "commits",
            lambda values: values[
                history.loc[values.index, "week"]
                >= cutoff - pd.Timedelta(weeks=3)
            ].sum(),
        ),
        commits_last_12w=("commits", "sum"),
        commits_active_weeks_12w=(
            "commits",
            lambda values: (values > 0).sum()
        ),
    )

    target_values = (
        target.groupby("repo_id")["stars"]
        .sum()
        .rename("stars_next_4w")
    )
    features = features.join(target_values)

    metadata = (
        df[df["repo_id"].isin(features.index)]
        .sort_values(["repo_id", "week"])
        .groupby("repo_id")
        .first()[["full_name", "created_at"]]
    )
    features = features.join(metadata)

    cutoff_utc = cutoff.tz_localize("UTC")
    features["repo_age_weeks"] = (
        (cutoff_utc - features["created_at"])
        .dt.total_seconds()
        / (7 * 24 * 3600)
    ).clip(lower=0)

    features = features.dropna(
        subset=["stars_next_4w", "repo_age_weeks"]
    )

    if features.empty:
        raise ValueError(f"Нет полных наблюдений для origin {cutoff.date()}")

    return features.reset_index()


def calculate_metrics(actual, predicted):
    """Рассчитать ошибки и корреляцию ранжирования."""
    value = spearmanr(actual, predicted).statistic
    return {
        "mae": mean_absolute_error(actual, predicted),
        "rmse": np.sqrt(mean_squared_error(actual, predicted)),
        "r2": r2_score(actual, predicted),
        "spearman": value if np.isfinite(value) else 0.0,
    }


def fit_and_predict(train_data, test_data):
    """Обучить Ridge на ранних origins и предсказать поздний origin."""
    feature_columns = [
        "stars_last_4w",
        "stars_last_12w",
        "stars_active_weeks_12w",
        "commits_last_4w",
        "commits_last_12w",
        "commits_active_weeks_12w",
        "repo_age_weeks",
    ]

    x_train = np.log1p(train_data[feature_columns].astype(float))
    y_train = np.log1p(train_data["stars_next_4w"].astype(float))
    x_test = np.log1p(test_data[feature_columns].astype(float))

    model = make_pipeline(
        StandardScaler(),
        Ridge(alpha=10.0),
    )
    model.fit(x_train, y_train)

    ridge_prediction = np.maximum(
        0,
        np.expm1(model.predict(x_test)),
    )
    baseline_prediction = test_data["stars_last_4w"].clip(
        lower=0
    ).to_numpy()
    actual = test_data["stars_next_4w"].to_numpy()

    metrics = []
    for name, prediction in (
        ("baseline_last_4w", baseline_prediction),
        ("ridge_log1p", ridge_prediction),
    ):
        values = calculate_metrics(actual, prediction)
        values.update(
            {
                "model": name,
                "train_origins": ",".join(
                    origin.date().isoformat()
                    for origin in TRAIN_ORIGINS
                ),
                "test_origin": TEST_ORIGIN.date().isoformat(),
                "horizon_weeks": HORIZON_WEEKS,
                "train_rows": len(train_data),
                "test_repos": len(test_data),
            }
        )
        metrics.append(values)

    predictions = test_data[
        [
            "repo_id",
            "full_name",
            "stars_next_4w",
            "stars_last_4w",
        ]
    ].copy()
    predictions["baseline_prediction"] = baseline_prediction
    predictions["ridge_prediction"] = ridge_prediction
    predictions["test_origin"] = TEST_ORIGIN.date().isoformat()

    return pd.DataFrame(metrics), predictions


def save_plot(predictions):
    """Сохранить график фактических и предсказанных значений."""
    figure_path = FIGURES / "task4_actual_vs_predicted.png"
    FIGURES.mkdir(parents=True, exist_ok=True)

    actual = predictions["stars_next_4w"].to_numpy()
    baseline = predictions["baseline_prediction"].to_numpy()
    ridge = predictions["ridge_prediction"].to_numpy()
    limit = max(
        float(actual.max()),
        float(baseline.max()),
        float(ridge.max()),
        1.0,
    )

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.5))

    for axis, prediction, title in (
        (
            axes[0],
            baseline,
            "Baseline: предыдущие 4 недели",
        ),
        (
            axes[1],
            ridge,
            "Ridge на log1p-признаках",
        ),
    ):
        axis.scatter(actual + 1, prediction + 1, s=10, alpha=0.25)
        axis.plot(
            [1, limit + 1],
            [1, limit + 1],
            "--",
            color="gray",
        )
        axis.set_title(title)
        axis.set_xlabel("Фактически, звёзд + 1")
        axis.set_ylabel("Предсказано, звёзд + 1")
        axis.set_xscale("log")
        axis.set_yscale("log")

    fig.suptitle(
        "Прогноз новых звёзд: origin 25.10.2026, "
        "горизонт 4 недели"
    )
    fig.tight_layout()
    fig.savefig(figure_path, dpi=160, bbox_inches="tight")
    plt.close(fig)
    return figure_path


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)

    all_features = []
    for origin in [*TRAIN_ORIGINS, TEST_ORIGIN]:
        current = make_features(load_data(), origin)
        current["origin"] = origin.date().isoformat()
        all_features.append(current)

    train_origin_names = {
        origin.date().isoformat() for origin in TRAIN_ORIGINS
    }
    train_data = pd.concat(
        [
            data
            for data in all_features
            if data["origin"].iloc[0] in train_origin_names
        ],
        ignore_index=True,
    )
    test_data = next(
        data
        for data in all_features
        if data["origin"].iloc[0] == TEST_ORIGIN.date().isoformat()
    )

    metrics, predictions = fit_and_predict(train_data, test_data)

    metrics_path = OUTPUT / "task4_metrics.csv"
    predictions_path = OUTPUT / "task4_predictions.csv"
    metrics.to_csv(metrics_path, index=False, encoding="utf-8-sig")
    predictions.to_csv(
        predictions_path,
        index=False,
        encoding="utf-8-sig",
    )
    figure_path = save_plot(predictions)

    print(f"Обучающих строк: {len(train_data)}")
    print(f"Тестовых репозиториев: {len(test_data)}")
    print(f"Метрики: {metrics_path}")
    print(f"Предсказания: {predictions_path}")
    print(f"График: {figure_path}")
    print(metrics.to_string(index=False))


if __name__ == "__main__":
    main()
