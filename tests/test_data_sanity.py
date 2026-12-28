"""資料完整性:OHLC 自洽、無斷層、MOVE 不過時。catch Yahoo 壞 tick / 漏抓。"""
from pathlib import Path
import pandas as pd
from src.sessions import TW_SATURDAY_MAKEUP_LAST, drop_invalid_tw_sessions

TOL = 1e-6
ROOT = Path(__file__).resolve().parents[1]


def test_ohlc_consistent(taiex):
    assert (taiex["high"] >= taiex["low"] - TOL).all(), "high < low"
    assert (taiex["high"] >= taiex["close"] - TOL).all(), "high < close"
    assert (taiex["close"] >= taiex["low"] - TOL).all(), "close < low"
    assert (taiex["high"] >= taiex["open"] - TOL).all() and (taiex["open"] >= taiex["low"] - TOL).all()
    assert (taiex["close"] > 0).all()


def test_no_nan_close(taiex):
    assert taiex["close"].notna().all()


def test_no_crazy_daily_move(taiex):
    chg = taiex["close"].pct_change().abs().dropna()
    assert (chg < 0.11).all(), f"單日漲跌 ≥11%(壞 tick?)最大 {chg.max():.3f}"


def test_move_positive(move):
    assert (move > 0).all() and move.notna().all()


def test_move_freshness(taiex, move):
    """MOVE(美債, 晚台股 ~1 日)落後台股最新日 ≤ 5 個交易日。"""
    lag = pd.bdate_range(move.index[-1], taiex.index[-1]).size - 1
    assert lag <= 5, f"MOVE 落後 {lag} 個交易日(抓取可能壞了)"


def test_dates_sorted_unique(taiex, move):
    for s in (taiex.index, move.index):
        assert s.is_monotonic_increasing and s.is_unique


def _assert_no_invalid_tw_sessions(idx, label):
    wd = pd.DatetimeIndex(idx).day_of_week
    sundays = pd.DatetimeIndex(idx)[wd == 6]
    assert len(sundays) == 0, f"{label} 含週日 bar(台股無週日盤): {[str(d.date()) for d in sundays[:5]]}"
    late_sat = pd.DatetimeIndex(idx)[(wd == 5) & (pd.DatetimeIndex(idx) > TW_SATURDAY_MAKEUP_LAST)]
    assert len(late_sat) == 0, f"{label} 含 2018 後週六 bar: {[str(d.date()) for d in late_sat[:5]]}"


def test_no_weekend_or_sunday_bars(taiex, move):
    """台股無週日盤;2018 後亦無週六補行交易。MOVE 為美債,週末必無 bar。"""
    _assert_no_invalid_tw_sessions(taiex.index, "TAIEX")
    assert (pd.DatetimeIndex(move.index).day_of_week < 5).all(), "MOVE 含週末 bar"
    for ticker in ("0050", "0056", "00631L"):
        etf = pd.read_csv(ROOT / f"data/raw/etf_{ticker}.csv", parse_dates=["date"])
        _assert_no_invalid_tw_sessions(etf["date"], f"ETF {ticker}")
    pcr = pd.read_csv(ROOT / "data/raw/taifex_pcr.csv", parse_dates=["date"])
    _assert_no_invalid_tw_sessions(pcr["date"], "P/C")


def test_drop_invalid_tw_sessions_removes_sunday_bar():
    idx = pd.to_datetime(["2026-09-18", "2026-09-20", "2026-09-21"])
    df = pd.DataFrame({"close": [1.0, 2.0, 3.0]}, index=idx)
    out = drop_invalid_tw_sessions(df)
    assert list(out.index) == [pd.Timestamp("2026-09-18"), pd.Timestamp("2026-09-21")]
