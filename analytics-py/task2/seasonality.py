"""Задача 2: сезонность активности коммитов по данным GH Archive.

Ряд: PushEvent из core.gh_activity_hourly (UTC), период 1:
2018-01-01 .. 2025-04-30 включительно. Дальше в источнике ступенька
23.05.2025 и деградация 2026 (docs/gharchive-limits.md);
уровни сравнивать нельзя.

Что считается:
  1. качество ряда: пропущенные часы (NaN, а не 0), самый длинный пропуск, неполные сутки;
  2. профиль по часу суток (UTC), отдельно будни и выходные:
     средняя доля часа в сумме суток x 24 (1 = средний час).
     Доли, а не средние значения, чтобы рост активности за 7 лет
     не искажал профиль;
  3. профиль по дню недели (UTC): средняя доля дня в сумме недели x 7, только полные недели;
  4. сезонность по месяцам и тренд: STL-разложение (statsmodels)
     логарифма месячного ряда marts.gh_activity_monthly_valid,
     period=12. Значение месяца = события в час x 24
     (пропущенные часы не считаются нулями);
  5. сила сезонности Fs = max(0, 1 - Var(остаток) /
     Var(сезонность + остаток)) по STL: месячный ряд (period=12),
     суточный ряд (period=7), часовой ряд (period=24).

Метрика по умолчанию: число push-событий (events), аккаунты без
GitHub Apps (is_bot = false). Проверки устойчивости:
--bots include (все аккаунты) и --metric commits
(коммиты с отсечкой 100 на push).

Все времена в UTC. Часового пояса и страны в GH Archive нет, поэтому суточный профиль глобальный: он
смешивает рабочие часы разных поясов.

Запуск из корня репозитория:
    python analytics-py/task2/seasonality.py
    python analytics-py/task2/seasonality.py --bots include
    python analytics-py/task2/seasonality.py --metric commits
    python analytics-py/task2/seasonality.py --start 2018-01 --end 2022-12
    # проверка: без скачка 2023 года
Результаты: analytics-py/results/task2/*.csv, графики docs/figures/task2_*.png.
"""

import argparse
import os
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import URL  # noqa: E402
from statsmodels.tsa.seasonal import STL  # noqa: E402

PERIOD_START = pd.Timestamp("2018-01-01")  # UTC, без tz-метки
PERIOD_END = pd.Timestamp("2025-04-30 23:00")  # последний час периода 1
METRICS = ("events", "commits")
WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
MONTHS = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------- загрузка ----------


def make_engine():
    """DATABASE_URL, если задан; иначе POSTGRES_* из .env (порт по умолчанию 5432)."""
    load_dotenv()
    url = os.getenv("DATABASE_URL")
    if not url:
        url = URL.create(
            "postgresql+psycopg2",
            username=os.environ["POSTGRES_USER"],
            password=os.environ["POSTGRES_PASSWORD"],
            host=os.getenv("POSTGRES_HOST", "localhost"),
            port=int(os.getenv("POSTGRES_PORT", "5432")),
            database=os.environ["POSTGRES_DB"],
        )
    return create_engine(url)


def hourly_grid(start=PERIOD_START, end=PERIOD_END):
    return pd.date_range(start, end, freq="h")


def load_hourly(
        engine,
        metric="events",
        bots="exclude",
        start=PERIOD_START,
        end=PERIOD_END,
    ):
    """Часовой ряд PushEvent на полной сетке часов (UTC); отсутствующий час = NaN, не 0."""
    if metric not in METRICS or bots not in ("exclude", "include"):
        raise ValueError("metric: events|commits, bots: exclude|include")
    agg = (
        f"sum({metric}) FILTER (WHERE NOT is_bot)"
        if bots == "exclude"
        else f"sum({metric})"
    )
    sql = text(f"""
        SELECT (ts_hour AT TIME ZONE 'UTC') AS ts, {agg} AS value
        FROM core.gh_activity_hourly
        WHERE event_type = 'PushEvent'
          AND (ts_hour AT TIME ZONE 'UTC') BETWEEN :start AND :end
        GROUP BY 1 ORDER BY 1
    """)
    df = pd.read_sql(
        sql,
        engine,
        params={"start": start.to_pydatetime(), "end": end.to_pydatetime()},
        parse_dates=["ts"],
    )
    s = df.set_index("ts")["value"].astype(float)
    return s.reindex(hourly_grid(start, end))


def load_monthly_rate(
        engine,
        metric="events",
        bots="exclude",
        start=PERIOD_START,
        end=PERIOD_END
    ):
    """Месячный ряд из marts.gh_activity_monthly_valid: значение в час x 24 («в сутки»).

    Делим на число присутствующих часов, поэтому пропущенные часы
    не занижают месяц и не считаются нулями. Месяцы с known_gap
    считаются пропусками (NaN). Возвращает ряд на сетке месяцев
    и список месяцев с known_gap.
    """
    if metric not in METRICS or bots not in ("exclude", "include"):
        raise ValueError("metric: events|commits, bots: exclude|include")
    agg = (
        f"sum({metric}) FILTER (WHERE NOT is_bot)"
        if bots == "exclude"
        else f"sum({metric})"
    )
    sql = text(
        """
        SELECT month, {agg} AS value,
               max(hours_present) AS hours_present,
               bool_or(known_gap) AS known_gap
        FROM marts.gh_activity_monthly_valid
        WHERE event_type = 'PushEvent'
          AND month BETWEEN :start AND :end
        GROUP BY month
        ORDER BY month
        """.format(agg=agg)
    )
    df = pd.read_sql(
        sql, engine, params={"start": start.date(), "end": end.date()}, parse_dates=["month"]
    )
    df = df.set_index("month")
    rate = df["value"].astype(float) / df["hours_present"].astype(float) * 24
    gap_months = list(df.index[df["known_gap"].fillna(False).astype(bool)])
    rate = rate.where(~df["known_gap"].fillna(False).astype(bool))
    grid = pd.date_range(start.replace(day=1), end, freq="MS")
    return rate.reindex(grid), gap_months


def parse_period(start="2018-01", end="2025-04"):
    """'YYYY-MM' .. 'YYYY-MM' - конец включительно.
    Только внутри периода 1.
    """
    first = pd.Timestamp(f"{start}-01")
    last = pd.Timestamp(f"{end}-01") + pd.offsets.MonthEnd(0) + pd.Timedelta(hours=23)
    if first < PERIOD_START or last > PERIOD_END:
        raise ValueError(
            "период должен лежать внутри 2018-01..2025-04: дальше уровни несопоставимы"
        )
    if (last.year - first.year) * 12 + last.month - first.month + 1 < 36:
        raise ValueError("нужно не меньше 36 месяцев (3 годовых цикла) для STL")
    return first, last


# ---------- расчёты (чистые функции) ----------


def quality_summary(s):
    """Сводка по пропускам часового ряда."""
    missing = s.isna()
    runs = (missing != missing.shift()).cumsum()
    longest = int(missing.groupby(runs).sum().max()) if missing.any() else 0
    per_day = s.groupby(s.index.floor("D")).count()
    return {
        "hours_total": int(len(s)),
        "hours_missing": int(missing.sum()),
        "share_missing_pct": round(100 * missing.mean(), 3),
        "longest_gap_hours": longest,
        "days_total": int(len(per_day)),
        "days_incomplete": int((per_day < 24).sum()),
    }


def hour_of_day_profile(s):
    """Средняя доля часа в сумме суток x 24 (1 = средний час), по дням без пропусков, в UTC.

    Колонки: all, weekday (пн-пт), weekend (сб-вс).
    """
    df = pd.DataFrame({"v": s})
    day = df.index.floor("D")
    df = df[df["v"].groupby(day).transform("count") == 24]
    day = df.index.floor("D")
    share = df["v"] / df["v"].groupby(day).transform("sum") * 24
    weekend = np.asarray(df.index.dayofweek >= 5)
    out = pd.DataFrame(
        {
            "all": share.groupby(df.index.hour).mean(),
            "weekday": share[~weekend].groupby(df.index[~weekend].hour).mean(),
            "weekend": share[weekend].groupby(df.index[weekend].hour).mean(),
        }
    )
    out.index.name = "hour_utc"
    return out


def weekday_profile(s):
    """Средняя доля дня недели в сумме недели x 7 (1 = средний день).

    Используются только полные недели пн-вс в UTC.
    """
    d = s.resample("D").sum(min_count=24).dropna()
    week = d.index.to_period("W-SUN")
    d = d[d.groupby(week).transform("count") == 7]
    week = d.index.to_period("W-SUN")
    share = d / d.groupby(week).transform("sum") * 7
    out = share.groupby(d.index.dayofweek).mean().rename("index").to_frame()
    out.index.name = "weekday"  # 0 = понедельник
    return out


def seasonal_strength(seasonal, resid):
    """Fs = max(0, 1 - Var(R) / Var(S + R)).
    S - сезонность, R - остаток.
    """
    return float(max(0.0, 1 - np.var(resid) / np.var(np.asarray(seasonal) + np.asarray(resid))))


def stl_strength(series, period, seasonal):
    """STL по логарифму ряда (пропуски линейно интерполированы); возвращает силу сезонности."""
    y = np.log(series.interpolate(limit_direction="both").clip(lower=1))
    res = STL(y, period=period, seasonal=seasonal, robust=True).fit()
    return seasonal_strength(res.seasonal, res.resid), res


def stl_monthly(rate):
    """STL (period=12, robust) по логарифму месячного ряда.

    Возвращает таблицу наблюдений и словарь сил сезонности
    и тренда. Индекс сезонности нормирован так, что
    среднее геометрическое за 12 месяцев равно 1.
    """
    filled = rate.interpolate(limit_direction="both")
    y = np.log(filled)
    res = STL(y, period=12, seasonal=13, robust=True).fit()
    by_month = res.seasonal.groupby(res.seasonal.index.month).mean()
    shift = by_month.mean()
    out = pd.DataFrame(
        {
            "observed_per_day": rate,
            "interpolated": rate.isna(),
            "interpolated_value": np.exp(y),
            "trend_per_day": np.exp(res.trend),
            "seasonal_index": np.exp(res.seasonal - shift),
            "resid_log": res.resid,
        }
    )
    strengths = {
        "seasonal_strength_monthly": seasonal_strength(res.seasonal, res.resid),
        "trend_strength_monthly": float(
            max(0.0, 1 - np.var(res.resid) / np.var(res.trend + res.resid))
        ),
    }
    return out, strengths


def month_profile(stl_table, rate):
    """Индекс по календарным месяцам: из STL и простой индекс
    "месяц / среднее года" для полных лет.

    Простой индекс искажён ростом активности внутри года
    (январь занижен, ноябрь завышен), поэтому в выводах
    используется STL; простой приведён только для сравнения.
    """
    stl_idx = stl_table["seasonal_index"].groupby(stl_table.index.month).mean()
    full_years = rate.groupby(rate.index.year).transform("count") == 12
    r = rate[full_years]
    simple = (r / r.groupby(r.index.year).transform("mean")).groupby(r.index.month).mean()
    out = pd.DataFrame({"stl_index": stl_idx, "simple_index": simple})
    out.index.name = "month"
    return out


def summarize(hour_prof, week_prof, month_prof, strengths):
    """Ключевые числа для текста статьи."""
    wd = hour_prof["weekday"]
    wk = week_prof["index"]
    return {
        "hour_peak_utc": int(wd.idxmax()),
        "hour_peak_index": round(float(wd.max()), 3),
        "hour_trough_utc": int(wd.idxmin()),
        "hour_trough_index": round(float(wd.min()), 3),
        "hour_peak_to_trough": round(float(wd.max() / wd.min()), 2),
        "weekend_vs_weekday_ratio": round(float(wk.loc[[5, 6]].mean() / wk.loc[:4].mean()), 3),
        "weekday_peak": WEEKDAYS[int(wk.idxmax())],
        "weekday_trough": WEEKDAYS[int(wk.idxmin())],
        "month_peak": MONTHS[int(month_prof["stl_index"].idxmax()) - 1],
        "month_peak_index": round(float(month_prof["stl_index"].max()), 3),
        "month_trough": MONTHS[int(month_prof["stl_index"].idxmin()) - 1],
        "month_trough_index": round(float(month_prof["stl_index"].min()), 3),
        **{k: round(v, 3) for k, v in strengths.items()},
    }


# ---------- графики ----------


def plot_profiles(hour_prof, week_prof, month_prof, title, path):
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.2))
    ax = axes[0]
    ax.plot(hour_prof.index, hour_prof["weekday"], marker="o", ms=3, label="будни (пн-пт)")
    ax.plot(hour_prof.index, hour_prof["weekend"], marker="o", ms=3, label="выходные (сб-вс)")
    ax.axhline(1, color="gray", lw=0.8, ls="--")
    ax.set(
        title="Час суток (UTC)",
        xlabel="час, UTC",
        ylabel="индекс (1 = средний час)",
        xticks=range(0, 24, 3),
    )
    ax.legend()
    ax = axes[1]
    ax.bar(WEEKDAYS, week_prof["index"].reindex(range(7)).values, color="#4c78a8")
    ax.axhline(1, color="gray", lw=0.8, ls="--")
    ax.set(title="День недели (UTC)", ylabel="индекс (1 = средний день)")
    ax = axes[2]
    ax.plot(MONTHS, month_prof["stl_index"].reindex(range(1, 13)).values, marker="o")
    ax.axhline(1, color="gray", lw=0.8, ls="--")
    ax.set(title="Месяц года (сезонная компонента STL)", ylabel="индекс (1 = средний месяц)")
    fig.suptitle(title, y=1.02)
    fig.tight_layout()
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def plot_stl(stl_table, title, path):
    fig, axes = plt.subplots(4, 1, figsize=(10, 9), sharex=True)
    t = stl_table
    axes[0].plot(t.index, t["observed_per_day"], marker="o", ms=2.5, lw=1)
    miss = t[t["interpolated"]]
    if len(miss):
        axes[0].scatter(
            miss.index,
            t.loc[miss.index, "interpolated_value"],
            color="red",
            s=18,
            zorder=3,
            label="пропуск (интерполяция)",
        )
        axes[0].legend()
    axes[0].set_ylabel("в сутки")
    axes[1].plot(t.index, t["trend_per_day"], color="#d62728")
    axes[1].set_ylabel("тренд")
    axes[2].plot(t.index, t["seasonal_index"], color="#2ca02c")
    axes[2].axhline(1, color="gray", lw=0.8, ls="--")
    axes[2].set_ylabel("сезонность (индекс)")
    axes[3].plot(t.index, t["resid_log"], color="#7f7f7f")
    axes[3].axhline(0, color="gray", lw=0.8, ls="--")
    axes[3].set_ylabel("остаток (log)")
    for ax in axes[:2]:
        ax.set_yscale("log")
    fig.suptitle(title)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


# ---------- запуск ----------


def analyse(hourly, monthly_rate, gap_months=()):
    """Все расчёты по уже загруженным рядам. Возвращает словарь таблиц и сводок."""
    quality = quality_summary(hourly)
    quality.update(
        {
            "months_total": int(len(monthly_rate)),
            "months_known_gap": len(gap_months),
            "months_interpolated": int(monthly_rate.isna().sum()),
        }
    )
    hour_prof = hour_of_day_profile(hourly)
    week_prof = weekday_profile(hourly)
    stl_table, strengths = stl_monthly(monthly_rate)
    month_prof = month_profile(stl_table, monthly_rate)

    daily = hourly.resample("D").sum(min_count=24)
    strengths["seasonal_strength_weekly_daily_series"], _ = stl_strength(
        daily, period=7, seasonal=35
    )
    strengths["seasonal_strength_daily_hourly_series"], _ = stl_strength(
        hourly, period=24, seasonal=25
    )
    return {
        "quality": quality,
        "hour_prof": hour_prof,
        "week_prof": week_prof,
        "stl_table": stl_table,
        "month_prof": month_prof,
        "strengths": strengths,
        "summary": summarize(hour_prof, week_prof, month_prof, strengths),
    }


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Задача 2: сезонность активности коммитов "
        "(GH Archive)"
    )
    p.add_argument(
        "--metric",
        choices=METRICS,
        default="events",
        help="events = число push-событий, "
        "commits = коммиты (с отсечкой 100 на push)",
    )
    p.add_argument(
        "--bots",
        choices=("exclude", "include"),
        default="exclude",
        help="exclude = без GitHub Apps (is_bot = false)",
    )
    p.add_argument(
        "--start",
        default="2018-01",
        help="начало периода, YYYY-MM (по умолчанию 2018-01)"
    )
    p.add_argument(
        "--end",
        default="2025-04",
        help="конец периода включительно, YYYY-MM",
    )
    p.add_argument("--out-dir", default=str(REPO_ROOT / "analytics-py" / "results" / "task2"))
    p.add_argument("--fig-dir", default=str(REPO_ROOT / "docs" / "figures"))
    args = p.parse_args(argv)

    try:
        first, last = parse_period(args.start, args.end)
    except ValueError as e:
        sys.exit(str(e))
    engine = make_engine()
    hourly = load_hourly(engine, args.metric, args.bots, first, last)
    monthly_rate, gap_months = load_monthly_rate(engine, args.metric, args.bots, first, last)
    if hourly.notna().sum() == 0:
        sys.exit("Нет данных: core.gh_activity_hourly пуста? Загрузи дамп gharchive-2026-11-17.")
    res = analyse(hourly, monthly_rate, gap_months)

    tag = f"{args.metric}-{'humans' if args.bots == 'exclude' else 'all'}"
    default_period = (args.start, args.end) == ("2018-01", "2025-04")
    if not default_period:
        tag += f"_{args.start}_{args.end}"
    out, figs = Path(args.out_dir), Path(args.fig_dir)
    out.mkdir(parents=True, exist_ok=True)
    figs.mkdir(parents=True, exist_ok=True)
    res["hour_prof"].round(4).to_csv(out / f"profile_hour_{tag}.csv")
    res["week_prof"].round(4).to_csv(out / f"profile_weekday_{tag}.csv")
    res["month_prof"].round(4).to_csv(out / f"profile_month_{tag}.csv")
    res["stl_table"].round(4).to_csv(out / f"stl_monthly_{tag}.csv")
    pd.Series({**res["quality"], **res["summary"]}).to_csv(
        out / f"summary_{tag}.csv", header=["value"]
    )

    what = "push-события" if args.metric == "events" else "коммиты (отсечка 100 на push)"
    who = "без GitHub Apps" if args.bots == "exclude" else "все аккаунты"
    title = f"Сезонность: {what}, {who}, {args.start}..{args.end} (UTC)"
    plot_profiles(
        res["hour_prof"],
        res["week_prof"],
        res["month_prof"],
        title,
        figs / f"task2_profiles_{tag}.png",
    )
    plot_stl(
        res["stl_table"],
        f"STL месячного ряда: {what}, {who}",
        figs / f"task2_stl_monthly_{tag}.png",
    )

    print("Качество ряда:")
    for k, v in res["quality"].items():
        print(f"  {k}: {v}")
    if gap_months:
        print("  месяцы с known_gap:", ", ".join(m.strftime("%Y-%m") for m in gap_months))
    print("Ключевые числа:")
    for k, v in res["summary"].items():
        print(f"  {k}: {v}")
    print(f"CSV: {out}\nГрафики: {figs}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
