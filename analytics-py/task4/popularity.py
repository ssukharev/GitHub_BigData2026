
"""Минимальная воспроизводимая модель прогноза популярности репозиториев.

Прогноз: число новых звёзд за четыре недели после даты отсечения.
Признаки строятся только по данным до даты отсечения включительно.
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
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


REPO_ROOT = Path(__file__).resolve().parents[2]
INPUT = REPO_ROOT / "analytics-py" / "results" / "task4_star_weeks.csv"
OUTPUT = REPO_ROOT / "analytics-py" / "results" / "task4"
FIGURES = REPO_ROOT / "docs" / "figures"

CUTOFF = pd.Timestamp("2026-10-25")
HORIZON_WEEKS = 4
RANDOM_STATE = 42


def load_data():
    """Загрузить и проверить недельные данные."""
    df = pd.read_csv(INPUT, encoding="utf-8-sig")

    required = {
        "repo_id",
        "full_name",
        "created_at",
        "has_ci",
        "has_tests",
        "has_docker",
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
    df["commits"] = pd.to_numeric(df["commits"], errors="coerce").fillna(0)

    if df["stars"].isna().any():
        raise ValueError("В столбце stars найдены пропуски")

    if (df["stars"] < 0).any() or (df["commits"] < 0).any():
        raise ValueError("Найдены отрицательные значения stars или commits")

    return df


def encode_boolean(series):
    """Закодировать True/False/NULL, сохранив отдельный признак неизвестности."""
    values = series.map({True: 1.0, False: 0.0})
    unknown = values.isna().astype(float)
    return values.fillna(0.0), unknown


def make_features(df):
    """Построить признаки и цель для одного временного среза."""
    history_start = CUTOFF - pd.Timedelta(weeks=11)
    target_weeks = [
        CUTOFF + pd.Timedelta(weeks=i) for i in range(1, HORIZON_WEEKS + 1)
    ]

    history = df[df["week"].between(history_start, CUTOFF)].copy()
    target = df[df["week"].isin(target_weeks)].copy()

    target_counts = target.groupby("repo_id")["week"].nunique()
    complete_repos = target_counts[target_counts == HORIZON_WEEKS].index

    history = history[history["repo_id"].isin(complete_repos)]
    target = target[target["repo_id"].isin(complete_repos)]

    if target.empty:
        raise ValueError("Не найдено репозиториев с полным четырёхнедельным горизонтом")

    grouped = history.groupby("repo_id")

    features = grouped.agg(
        stars_last_4w=("stars", lambda x: x[history.loc[x.index, "week"]
                                           > CUTOFF - pd.Timedelta(weeks=4)].sum()),
        stars_last_12w=("stars", "sum"),
        stars_active_weeks_12w=("stars", lambda x: (x > 0).sum()),
        commits_last_4w=(
            "commits",
            lambda x: x[history.loc[x.index, "week"]
                        > CUTOFF - pd.Timedelta(weeks=4)].sum(),
        ),
        commits_last_12w=("commits", "sum"),
        commits_active_weeks_12w=("commits", lambda x: (x > 0).sum()),
    )

    target_values = target.groupby("repo_id")["stars"].sum().rename("stars_next_4w")
    features = features.join(target_values)

    metadata = (
        df[df["repo_id"].isin(features.index)]
        .sort_values(["repo_id", "week"])
        .groupby("repo_id")
        .first()[["full_name", "created_at", "has_ci", "has_tests", "has_docker"]]
    )
    features = features.join(metadata)

    cutoff_utc = CUTOFF.tz_localize("UTC")
    features["repo_age_weeks"] = (
        (cutoff_utc - features["created_at"]).dt.total_seconds() / (7 * 24 * 3600)
    ).clip(lower=0)

    for column in ("has_ci", "has_tests", "has_docker"):
        encoded, unknown = encode_boolean(features[column])
        features[column] = encoded
        features[f"{column}_unknown"] = unknown

    features = features.dropna(subset=["stars_next_4w", "repo_age_weeks"])

    if len(features) < 20:
        raise ValueError(f"Слишком мало наблюдений для модели: {len(features)}")

    return features.reset_index()


def calculate_metrics(actual, predicted):
    """Рассчитать метрики регрессии и ранжирования."""
    spearman = spearmanr(actual, predicted).statistic
    return {
        "mae": mean_absolute_error(actual, predicted),
        "rmse": np.sqrt(mean_squared_error(actual, predicted)),
        "r2": r2_score(actual, predicted),
        "spearman": spearman if np.isfinite(spearman) else 0.0,
    }


def train_and_evaluate(data):
    """Разделить репозитории, обучить Ridge и сравнить с baseline."""
    feature_columns = [
        "stars_last_4w",
        "stars_last_12w",
        "stars_active_weeks_12w",
        "commits_last_4w",
        "commits_last_12w",
        "commits_active_weeks_12w",
        "repo_age_weeks",
        "has_ci",
        "has_ci_unknown",
        "has_tests",
        "has_tests_unknown",
        "has_docker",
        "has_docker_unknown",
    ]

    train, test = train_test_split(
        data,
        test_size=0.2,
        random_state=RANDOM_STATE,
    )

    x_train = np.log1p(train[feature_columns].astype(float))
    x_test = np.log1p(test[feature_columns].astype(float))
    y_train = np.log1p(train["stars_next_4w"].astype(float))
    y_test = test["stars_next_4w"].astype(float)

    model = make_pipeline(
        StandardScaler(),
        Ridge(alpha=10.0),
    )
    model.fit(x_train, y_train)

    ridge_prediction = np.maximum(0, np.expm1(model.predict(x_test)))

    baseline_prediction = test["stars_last_4w"].clip(lower=0).to_numpy()

    metrics = []
    for name, prediction in (
        ("baseline_last_4w", baseline_prediction),
        ("ridge_log1p", ridge_prediction),
    ):
        values = calculate_metrics(y_test.to_numpy(), prediction)
        values.update(
            {
                "model": name,
                "cutoff": CUTOFF.date().isoformat(),
                "horizon_weeks": HORIZON_WEEKS,
                "train_repos": len(train),
                "test_repos": len(test),
            }
        )
        metrics.append(values)

    predictions = test[
        ["repo_id", "full_name", "stars_next_4w", "stars_last_4w"]
    ].copy()
    predictions["baseline_prediction"] = baseline_prediction
    predictions["ridge_prediction"] = ridge_prediction
    predictions["split"] = "test"

    return pd.DataFrame(metrics), predictions


def save_plot(predictions):
    """Сохранить график фактических и предсказанных значений."""
    figure_path = FIGURES / "task4_actual_vs_predicted.png"
    FIGURES.mkdir(parents=True, exist_ok=True)

    actual = predictions["stars_next_4w"].to_numpy()
    ridge = predictions["ridge_prediction"].to_numpy()
    baseline = predictions["baseline_prediction"].to_numpy()

    limit = max(float(actual.max()), float(ridge.max()), float(baseline.max()), 1.0)

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.5))

    axes[0].scatter(actual + 1, baseline + 1, s=10, alpha=0.25)
    axes[0].plot([1, limit + 1], [1, limit + 1], "--", color="gray")
    axes[0].set_title("Baseline: последние 4 недели")
    axes[0].set_xlabel("Фактически, звёзд + 1")
    axes[0].set_ylabel("Предсказано, звёзд + 1")
    axes[0].set_xscale("log")
    axes[0].set_yscale("log")

    axes[1].scatter(actual + 1, ridge + 1, s=10, alpha=0.25)
    axes[1].plot([1, limit + 1], [1, limit + 1], "--", color="gray")
    axes[1].set_title("Ridge на log1p-признаках")
    axes[1].set_xlabel("Фактически, звёзд + 1")
    axes[1].set_ylabel("Предсказано, звёзд + 1")
    axes[1].set_xscale("log")
    axes[1].set_yscale("log")

    fig.suptitle(
        "Прогноз новых звёзд на 4 недели "
        f"(отсечение {CUTOFF.date()})"
    )
    fig.tight_layout()
    fig.savefig(figure_path, dpi=160, bbox_inches="tight")
    plt.close(fig)

    return figure_path


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)

    data = make_features(load_data())
    metrics, predictions = train_and_evaluate(data)

    metrics_path = OUTPUT / "task4_metrics.csv"
    predictions_path = OUTPUT / "task4_predictions.csv"

    metrics.to_csv(metrics_path, index=False, encoding="utf-8-sig")
    predictions.to_csv(predictions_path, index=False, encoding="utf-8-sig")
    figure_path = save_plot(predictions)

    print(f"Наблюдений: {len(data)}")
    print(f"Метрики: {metrics_path}")
    print(f"Предсказания: {predictions_path}")
    print(f"График: {figure_path}")
    print()
    print(metrics.to_string(index=False, float_format=lambda value: f"{value:.4f}"))


if __name__ == "__main__":
    main()
