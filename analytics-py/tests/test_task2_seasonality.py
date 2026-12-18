"""Тесты расчётов задачи 2.
Без базы и сети; пропускаются, если нет pandas/statsmodels/matplotlib.
"""
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pd = pytest.importorskip("pandas")
pytest.importorskip("statsmodels")
pytest.importorskip("matplotlib")
pytest.importorskip("sqlalchemy")
pytest.importorskip("dotenv")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "task2"))
import seasonality as sz  # noqa: E402

MONTH = np.array([0.92, 0.97, 1.03, 1.02, 1.03, 1.00, 0.95, 0.93, 1.04, 1.07, 1.06, 0.88])
MONTH_TRUE = MONTH / np.exp(np.log(MONTH).mean())
# индекс сезонности: среднее геометрическое = 1


def true_hour(h):
    return 1 + 0.6 * np.sin(2 * np.pi * (h - 9) / 24)   # пик в 15:00 UTC, минимум в 03:00


def make_hourly(
        start="2019-01-01",
        end="2021-12-31 23:00",
        growth=1.2,
        noise=0.02,
        drop=0,
        seed=0,
    ):
    """Часовой ряд с известной сезонностью и ростом.
    Параметр drop задает число часов, замененных на NaN.
    """
    idx = pd.date_range(start, end, freq="h")
    rng = np.random.default_rng(seed)
    n = len(idx)
    v = (1e5 * np.exp(np.linspace(0, growth, n)) * true_hour(idx.hour.values)
         * np.where(idx.dayofweek.values >= 5, 0.6, 1.0) * MONTH[idx.month.values - 1]
         * np.exp(rng.normal(0, noise, n)))
    s = pd.Series(v, index=idx)
    if drop:
        s.iloc[rng.choice(n, drop, replace=False)] = np.nan
    return s


def monthly_rate_of(hourly):
    return hourly.resample("MS").mean() * 24


def test_hour_profile_recovers_pattern_and_is_not_biased_by_growth():
    prof = sz.hour_of_day_profile(make_hourly(growth=2.3))        # рост в 10 раз за период
    expected = true_hour(np.arange(24)) / true_hour(np.arange(24)).mean()
    assert np.abs(prof["all"].values - expected).max() < 0.02
    assert int(prof["weekday"].idxmax()) == 15 and int(prof["weekday"].idxmin()) == 3
    assert prof["all"].mean() == pytest.approx(1.0, abs=1e-9)


def test_hour_profile_ignores_incomplete_days():
    prof = sz.hour_of_day_profile(make_hourly(drop=300))
    expected = true_hour(np.arange(24)) / true_hour(np.arange(24)).mean()
    assert np.abs(prof["all"].values - expected).max() < 0.02


def test_weekday_profile_recovers_weekend_effect():
    prof = sz.weekday_profile(make_hourly())["index"]
    assert prof.loc[[5, 6]].mean() / prof.loc[:4].mean() == pytest.approx(0.6, abs=0.02)
    assert prof.sum() == pytest.approx(7.0, abs=1e-9)


def test_missing_hours_are_not_zeros():
    s = make_hourly(drop=50)
    assert s.isna().sum() == 50
    # нули в пропусках дали бы провалы профиля
    assert sz.hour_of_day_profile(s)["all"].min() > 0.3



def test_quality_summary_counts_gaps():
    s = make_hourly(start="2020-01-01", end="2020-01-10 23:00")
    s.iloc[30:33] = np.nan                                   # 3 часа подряд
    s.iloc[100] = np.nan
    q = sz.quality_summary(s)
    assert q["hours_total"] == 240 and q["hours_missing"] == 4
    assert q["longest_gap_hours"] == 3 and q["days_incomplete"] == 2


def test_seasonal_strength_bounds():
    t = np.arange(240)
    season = np.sin(2 * np.pi * t / 12)
    noise = np.random.default_rng(1).normal(0, 0.05, 240)
    assert sz.seasonal_strength(season, noise) > 0.95
    assert sz.seasonal_strength(0.01 * season, noise) < 0.2
    assert sz.seasonal_strength(np.zeros(240), noise) == 0.0


def test_stl_monthly_recovers_month_effect():
    rate = monthly_rate_of(make_hourly(start="2018-01-01", end="2024-12-31 23:00"))
    table, strengths = sz.stl_monthly(rate)
    est = table["seasonal_index"].groupby(table.index.month).mean()
    assert np.abs(est.values - MONTH_TRUE).max() < 0.01
    assert (
        strengths["seasonal_strength_monthly"] > 0.9
        and strengths["trend_strength_monthly"] > 0.9
    )
    assert not table["interpolated"].any()


def test_stl_monthly_handles_missing_months_by_interpolation():
    rate = monthly_rate_of(make_hourly(start="2018-01-01", end="2024-12-31 23:00"))
    rate.iloc[[20, 21]] = np.nan                             # два месяца с known_gap
    table, _ = sz.stl_monthly(rate)
    assert int(table["interpolated"].sum()) == 2
    est = table["seasonal_index"].groupby(table.index.month).mean()
    assert np.abs(est.values - MONTH_TRUE).max() < 0.02


def test_simple_month_index_is_biased_by_growth_but_stl_is_not():
    rate = monthly_rate_of(make_hourly(start="2018-01-01", end="2024-12-31 23:00", growth=1.2))
    table, _ = sz.stl_monthly(rate)
    prof = sz.month_profile(table, rate)
    stl_err = np.abs(prof["stl_index"].values - MONTH_TRUE).max()
    simple_err = np.abs(prof["simple_index"].values - MONTH_TRUE).max()
    assert stl_err < 0.01 < simple_err


def test_analyse_end_to_end_on_synthetic_series():
    hourly = make_hourly(start="2018-01-01", end="2021-12-31 23:00", drop=40)
    res = sz.analyse(hourly, monthly_rate_of(hourly))
    summ = res["summary"]
    assert summ["hour_peak_utc"] == 15 and summ["hour_trough_utc"] == 3
    assert summ["weekend_vs_weekday_ratio"] == pytest.approx(0.6, abs=0.03)
    assert summ["month_trough"] == "дек" and summ["month_peak"] == "окт"
    assert res["quality"]["hours_missing"] == 40
    assert summ["seasonal_strength_monthly"] > 0.9


def test_plots_are_written(tmp_path):
    hourly = make_hourly(start="2018-01-01", end="2020-12-31 23:00")
    res = sz.analyse(hourly, monthly_rate_of(hourly))
    sz.plot_profiles(res["hour_prof"], res["week_prof"], res["month_prof"], "t", tmp_path / "p.png")
    sz.plot_stl(res["stl_table"], "t", tmp_path / "s.png")
    assert (tmp_path / "p.png").stat().st_size > 1000 and (tmp_path / "s.png").stat().st_size > 1000


def test_loader_rejects_unknown_options():
    with pytest.raises(ValueError):
        sz.load_hourly(None, metric="actors")
    with pytest.raises(ValueError):
        sz.load_monthly_rate(None, bots="maybe")
