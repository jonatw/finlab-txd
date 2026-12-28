"""curve.csv → site/data/health.json:paper-lane 健康監控。

兩塊(回答「策略是不是還有用」,比 Sharpe-over-time 直接):
 A. 實單 vs 期望帶:對策略歷史日報酬做 block-bootstrap(21日塊),產 1 年累積報酬的 5–95% 帶,
    把 deploy 後的真實 NAV 疊上去 —— 掉到 p5 之下 = 低於回測預期(decay 證據)。
 B. DD 斷路器:當前回撤 vs 歷史 MDD(2016+/全期)+ bootstrap 5% 尾 —— 破歷史 MDD = 真正的早期警報。

lane_health(GREEN / YELLOW / RED)對齊 docs/paper-lane-review.md:
- RED:收盤回撤跌破 **deploy 前** 全期回測 MDD(預先登記停錶線,MODEL-BREACH)。
  停錶線固定,不隨 live 把 mdd_full 往下推。
- YELLOW:實單跌破同期 p5、當前回撤達 **deploy 前** 2016+ MDD、或跌破 bootstrap 1 年尾部 MDD
- GREEN:以上皆未觸發

確定性(seed 固定);每日重算,band 幾乎不動、live 每天長一格。
誠實:期望帶假設報酬分布不變(stationary);paper-lane 初期資料少 = 無統計檢力,面板先把警戒線畫好等資料長。
"""
from __future__ import annotations
import json
from pathlib import Path
import numpy as np
import pandas as pd
from src.config import PAPER_DEPLOY_DATE

ROOT = Path(__file__).resolve().parents[1]
CURVE = ROOT / "data" / "derived" / "curve.csv"
OUT = ROOT / "site" / "data" / "health.json"
HORIZON, NBOOT, BLOCK, SEED = 252, 2000, 21, 42


def block_bootstrap_paths(r: np.ndarray, horizon: int, nboot: int, block: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = len(r)
    nblocks = horizon // block + 1
    starts = rng.integers(0, n - block, size=(nboot, nblocks))
    paths = np.empty((nboot, horizon))
    for i in range(nboot):
        seg = np.concatenate([r[s:s + block] for s in starts[i]])[:horizon]
        paths[i] = np.cumprod(1.0 + seg)
    return paths


def evaluate_lane_health(live_nav, p5, dd) -> str:
    """Map paper-lane band + drawdown checks to GREEN / YELLOW / RED.

    Thresholds follow src/health.py semantics and docs/paper-lane-review.md:
    live below contemporaneous p5 = below backtest expectation; close DD through
    the full-sample MDD is the pre-registered stop.
    """
    current = float(dd["current_pct"])
    # Fixed pre-deploy stop. mdd_full_pct includes live data, so a breach that
    # later bounces would otherwise un-RED even while still through -34.44%.
    mdd_backtest = float(dd.get("mdd_backtest_pct", dd["mdd_full_pct"]))
    # Missing optional floors must not default to `current`: that would make
    # `current <= current + 1e-9` always true and falsely trigger YELLOW.
    mdd_2016 = float(dd.get("mdd_2016_pct", float("-inf")))
    tail = float(dd.get("tail_mdd_pct", float("-inf")))
    if current <= mdd_backtest + 1e-9:
        return "RED"
    # live 滿 HORIZON(252 格)後 band 不再延長:比「最新 live」對「band 末格 p5[-1]」,
    # 不可用同期索引 min(n,252)-1 把比較凍結在第 252 格(第 252 天在帶上就永不黃、帶下就永卡黃)。
    # 真滾動錐 vs 滿一年停用 p5 條件是設計題,留 jonatw 拍;本行只止凍結。
    below_p5 = len(live_nav) > 0 and len(p5) > 0 and float(live_nav[-1]) < float(p5[min(len(live_nav), len(p5)) - 1])
    if below_p5 or current <= mdd_2016 + 1e-9 or current <= tail + 1e-9:
        return "YELLOW"
    return "GREEN"


def compute_health(cv: pd.DataFrame) -> dict:
    """Build the health.json payload from a curve DataFrame (index=date)."""
    pnl = cv["pnl"].astype(float).values
    nav = cv["strategy"].astype(float)
    deploy = pd.Timestamp(PAPER_DEPLOY_DATE)

    paths = block_bootstrap_paths(pnl, HORIZON, NBOOT, BLOCK, SEED)
    pct = np.percentile(paths, [5, 25, 50, 75, 95], axis=0)

    live = nav[nav.index >= deploy]
    live = (live / live.iloc[0]) if len(live) else live

    dd = nav / nav.cummax() - 1
    # Freeze warning/stop floors on the pre-deploy backtest. Including live data
    # would let mdd_2016 / mdd_full ratchet down with paper-lane losses, so a
    # bounce could clear YELLOW/RED while still through the original thresholds.
    nav_backtest = nav[nav.index < deploy]
    if len(nav_backtest):
        dd_backtest = nav_backtest / nav_backtest.cummax() - 1
        mdd_backtest_pct = round(float(dd_backtest.min() * 100), 2)
        nav16 = nav_backtest[nav_backtest.index >= "2016-11-01"]
        dd16 = nav16 / nav16.cummax() - 1
        mdd_2016_pct = round(float(dd16.min() * 100), 2) if len(dd16) else mdd_backtest_pct
    else:
        mdd_backtest_pct = round(float(dd.min() * 100), 2)
        nav16 = nav[nav.index >= "2016-11-01"]
        dd16 = nav16 / nav16.cummax() - 1
        mdd_2016_pct = round(float(dd16.min() * 100), 2)
    boot_mdd = (paths / np.maximum.accumulate(paths, axis=1) - 1).min(axis=1)

    dd_payload = {
        "current_pct": round(float(dd.iloc[-1] * 100), 2),
        "mdd_2016_pct": mdd_2016_pct,
        "mdd_full_pct": round(float(dd.min() * 100), 2),
        "mdd_backtest_pct": mdd_backtest_pct,
        "tail_mdd_pct": round(float(np.percentile(boot_mdd, 5) * 100), 2),
    }
    live_nav = [round(float(x), 4) for x in live.values]
    p5 = [round(float(x), 4) for x in pct[0]]
    health = {
        "updated": str(cv.index[-1].date()),
        "deploy_date": str(deploy.date()),
        "horizon": HORIZON,
        "lane_health": evaluate_lane_health(live_nav, p5, dd_payload),
        "p5": p5,
        "p25": [round(float(x), 4) for x in pct[1]],
        "p50": [round(float(x), 4) for x in pct[2]],
        "p75": [round(float(x), 4) for x in pct[3]],
        "p95": [round(float(x), 4) for x in pct[4]],
        "live_nav": live_nav,
        "live_dates": [str(d.date()) for d in live.index],
        "dd": dd_payload,
        "note": "期望帶 = 策略歷史日報酬 block-bootstrap(21日塊×2000)的 1 年累積分布;假設分布不變。實單掉到 p5 下 = 低於回測預期。paper-lane 初期資料少、無統計檢力。lane_health: RED=收盤回撤跌破 deploy 前全期回測 MDD 停錶線; YELLOW=跌破 p5 或回撤達 deploy 前 2016+/bootstrap 尾; 否則 GREEN。mdd_full_pct 含 live,僅供對照;停錶線用固定的 mdd_backtest_pct。",
    }
    if "nav_next_open" in cv.columns:
        live_no = cv["nav_next_open"].astype(float)
        live_no = live_no[live_no.index >= deploy]
        if len(live_no):
            live_no = live_no / live_no.iloc[0]
            health["live_nav_next_open"] = [round(float(x), 4) for x in live_no.values]
            health["next_open_note"] = (
                "live_nav_next_open = 同一 paper-lane 窗、次日開盤成交對帳 NAV(起點=1);"
                "官方 live_nav 維持收盤→收盤連續口徑,避免改寫紙上追蹤。"
            )
    return health


def lane_health_for_curve(cv: pd.DataFrame) -> str:
    return compute_health(cv)["lane_health"]


def main():
    cv = pd.read_csv(CURVE, parse_dates=["date"]).set_index("date")
    health = compute_health(cv)
    OUT.write_text(json.dumps(health, ensure_ascii=False, separators=(",", ":")))
    d = health["dd"]
    print(f"✓ health.json: deploy {health['deploy_date']} | live {len(health['live_nav'])} 天 | "
          f"lane {health['lane_health']} | "
          f"DD now {d['current_pct']}% (2016 MDD {d['mdd_2016_pct']}%, backtest {d['mdd_backtest_pct']}%, full {d['mdd_full_pct']}%, tail {d['tail_mdd_pct']}%)")


if __name__ == "__main__":
    main()
