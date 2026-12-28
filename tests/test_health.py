"""health 監控:bootstrap 帶確定性 + 排序 + DD 欄位 sanity + 動態 lane_health。"""
import json
from pathlib import Path
import numpy as np
from src.health import (
    block_bootstrap_paths, HORIZON, NBOOT, BLOCK, SEED,
    evaluate_lane_health, compute_health,
)

ROOT = Path(__file__).resolve().parents[1]


def test_bootstrap_deterministic():
    r = np.array([0.01, -0.02, 0.005, 0.0, 0.03, -0.01] * 50, dtype=float)
    a = block_bootstrap_paths(r, HORIZON, NBOOT, BLOCK, SEED)
    b = block_bootstrap_paths(r, HORIZON, NBOOT, BLOCK, SEED)
    assert np.array_equal(a, b), "同 seed 應逐位元相同(CI 重現)"


def test_band_ordering(curve):
    r = curve["pnl"].astype(float).values
    paths = block_bootstrap_paths(r, HORIZON, NBOOT, BLOCK, SEED)
    p5, p50, p95 = np.percentile(paths, [5, 50, 95], axis=0)
    assert (p5 <= p50).all() and (p50 <= p95).all(), "百分位帶須 p5<=p50<=p95"
    assert paths.shape == (NBOOT, HORIZON)


def test_dd_sane(curve):
    nav = curve["strategy"].astype(float)
    dd = nav / nav.cummax() - 1
    assert float(dd.min()) <= 0 and float(dd.iloc[-1]) <= 0, "回撤非正"


def test_lane_health_green_when_inside_band_and_dd_mild():
    dd = {"current_pct": -8.0, "mdd_2016_pct": -20.0, "mdd_full_pct": -34.44,
          "mdd_backtest_pct": -34.44, "tail_mdd_pct": -27.5}
    assert evaluate_lane_health([1.0, 1.02], [0.95, 0.94], dd) == "GREEN"


def test_lane_health_green_when_optional_floors_missing():
    """缺 mdd_2016_pct / tail_mdd_pct 時不可把缺值當成 current,否則必誤觸 YELLOW。"""
    dd = {"current_pct": -8.0, "mdd_full_pct": -34.44, "mdd_backtest_pct": -34.44}
    assert evaluate_lane_health([1.0, 1.02], [0.95, 0.94], dd) == "GREEN"


def test_lane_health_yellow_when_live_below_p5():
    dd = {"current_pct": -12.0, "mdd_2016_pct": -20.0, "mdd_full_pct": -34.44,
          "mdd_backtest_pct": -34.44, "tail_mdd_pct": -27.5}
    assert evaluate_lane_health([1.0, 0.90], [0.98, 0.95], dd) == "YELLOW"


def test_lane_health_yellow_when_dd_reaches_2016_or_tail():
    mild_band = ([1.0, 0.99], [0.90, 0.90])
    dd_2016 = {"current_pct": -20.0, "mdd_2016_pct": -20.0, "mdd_full_pct": -34.44,
               "mdd_backtest_pct": -34.44, "tail_mdd_pct": -27.5}
    dd_tail = {"current_pct": -28.0, "mdd_2016_pct": -20.0, "mdd_full_pct": -34.44,
               "mdd_backtest_pct": -34.44, "tail_mdd_pct": -27.5}
    assert evaluate_lane_health(*mild_band, dd_2016) == "YELLOW"
    assert evaluate_lane_health(*mild_band, dd_tail) == "YELLOW"


def test_lane_health_red_when_full_mdd_breached():
    dd = {"current_pct": -34.44, "mdd_2016_pct": -20.0, "mdd_full_pct": -34.44,
          "mdd_backtest_pct": -34.44, "tail_mdd_pct": -27.5}
    assert evaluate_lane_health([1.0, 0.70], [0.95, 0.90], dd) == "RED"
    dd_worse = {"current_pct": -35.10, "mdd_2016_pct": -20.0, "mdd_full_pct": -35.10,
                "mdd_backtest_pct": -34.44, "tail_mdd_pct": -27.5}
    assert evaluate_lane_health([1.0, 0.68], [0.95, 0.90], dd_worse) == "RED"


def test_lane_health_stays_red_after_bounce_through_backtest_stop():
    """破固定回測停錶線後小幅反彈,即使 mdd_full 已被 live 推深,仍須維持 RED。"""
    dd_recovered = {
        "current_pct": -34.50,
        "mdd_2016_pct": -20.0,
        "mdd_full_pct": -35.10,       # live 已把全期 MDD 推到 -35.10
        "mdd_backtest_pct": -34.44,   # 預先登記停錶線不動
        "tail_mdd_pct": -27.5,
    }
    assert evaluate_lane_health([1.0, 0.69], [0.95, 0.90], dd_recovered) == "RED"


def test_lane_health_p5_check_not_frozen_after_horizon():
    """live 超過 HORIZON(252 格)後 band 不再延長:須比 live_nav[-1] 對 p5[-1],
    不可凍結在第 252 格(舊 min(n,252)-1 版:第 252 天在帶下就永卡黃、在帶上就永不黃)。"""
    dd = {"current_pct": -5.0, "mdd_2016_pct": -20.0, "mdd_full_pct": -34.44,
          "mdd_backtest_pct": -34.44, "tail_mdd_pct": -27.5}  # 回撤全無觸發,只測 p5 這層
    p5 = [0.95] * 5  # 模擬已走完的 band(短版 HORIZON=5)
    # band 末格在帶下、之後反彈到帶上 → 必須解黃
    live_recovered = [1.0, 0.90, 0.90, 0.90, 0.90, 1.01, 1.02]
    assert evaluate_lane_health(live_recovered, p5, dd) == "GREEN"
    # band 末格在帶上、之後跌破 → 必須轉黃
    live_broke = [1.0, 0.97, 0.97, 0.97, 0.97, 0.94, 0.90]
    assert evaluate_lane_health(live_broke, p5, dd) == "YELLOW"
    # 對照:未超過 HORIZON 時仍是同期格比較,行為不變
    assert evaluate_lane_health(live_recovered[:5], p5, dd) == "YELLOW"
    assert evaluate_lane_health(live_broke[:5], p5, dd) == "GREEN"
    # 邊界:空 live 或空 band → 不觸發 p5 這層
    assert evaluate_lane_health([], p5, dd) == "GREEN"
    assert evaluate_lane_health(live_broke, [], dd) == "GREEN"


def test_compute_health_freezes_pre_deploy_mdd_floors(curve):
    health = compute_health(curve)
    dd = health["dd"]
    assert "mdd_backtest_pct" in dd
    # 2016+ 警戒線須是 deploy 前回測值(~-20%),不可被 live -32% 回撤改寫。
    assert dd["mdd_2016_pct"] > -25.0
    assert dd["mdd_backtest_pct"] <= dd["mdd_full_pct"] + 1e-9


def test_live_curve_lane_health_is_not_stuck_green(curve):
    """目前 paper-lane 已長期跌破 p5 且回撤接近全期停錶線,不得再輸出 GREEN。"""
    health = compute_health(curve)
    assert health["lane_health"] in {"YELLOW", "RED"}
    # live 滿一年後 live_nav 會比 band 長;取同步格須走 min(),否則 IndexError
    n = min(len(health["live_nav"]), len(health["p5"]))
    assert n > 0
    assert health["live_nav"][-1] < health["p5"][n - 1]
    exported = json.loads((ROOT / "site/data/health.json").read_text())
    # 檔案可能尚未重生;動態計算才是準據。若已含 lane_health 則必須一致。
    if "lane_health" in exported:
        assert exported["lane_health"] == health["lane_health"]
