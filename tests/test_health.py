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
    dd = {"current_pct": -8.0, "mdd_2016_pct": -20.0, "mdd_full_pct": -34.44, "tail_mdd_pct": -27.5}
    assert evaluate_lane_health([1.0, 1.02], [0.95, 0.94], dd) == "GREEN"


def test_lane_health_yellow_when_live_below_p5():
    dd = {"current_pct": -12.0, "mdd_2016_pct": -20.0, "mdd_full_pct": -34.44, "tail_mdd_pct": -27.5}
    assert evaluate_lane_health([1.0, 0.90], [0.98, 0.95], dd) == "YELLOW"


def test_lane_health_yellow_when_dd_reaches_2016_or_tail():
    mild_band = ([1.0, 0.99], [0.90, 0.90])
    dd_2016 = {"current_pct": -20.0, "mdd_2016_pct": -20.0, "mdd_full_pct": -34.44, "tail_mdd_pct": -27.5}
    dd_tail = {"current_pct": -28.0, "mdd_2016_pct": -32.0, "mdd_full_pct": -34.44, "tail_mdd_pct": -27.5}
    assert evaluate_lane_health(*mild_band, dd_2016) == "YELLOW"
    assert evaluate_lane_health(*mild_band, dd_tail) == "YELLOW"


def test_lane_health_red_when_full_mdd_breached():
    dd = {"current_pct": -34.44, "mdd_2016_pct": -34.44, "mdd_full_pct": -34.44, "tail_mdd_pct": -27.5}
    assert evaluate_lane_health([1.0, 0.70], [0.95, 0.90], dd) == "RED"
    dd_worse = {"current_pct": -35.10, "mdd_2016_pct": -35.10, "mdd_full_pct": -35.10, "tail_mdd_pct": -27.5}
    assert evaluate_lane_health([1.0, 0.68], [0.95, 0.90], dd_worse) == "RED"


def test_live_curve_lane_health_is_not_stuck_green(curve):
    """目前 paper-lane 已長期跌破 p5 且回撤接近全期停錶線,不得再輸出 GREEN。"""
    health = compute_health(curve)
    assert health["lane_health"] in {"YELLOW", "RED"}
    n = len(health["live_nav"])
    assert n > 0
    assert health["live_nav"][-1] < health["p5"][n - 1]
    exported = json.loads((ROOT / "site/data/health.json").read_text())
    # 檔案可能尚未重生;動態計算才是準據。若已含 lane_health 則必須一致。
    if "lane_health" in exported:
        assert exported["lane_health"] == health["lane_health"]
