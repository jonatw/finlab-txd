"""TXD 擇時策略 — finlab-free 純函式版(從 finlab monorepo 搬出,參數凍結)。

TXD = TX 分級順勢×MOVE 槓桿 + DTP% 高波動關機濾網。
- spine = 收盤站上 MA60/120/200 的比例(0 / .33 / .67 / 1)
- lev   = MOVE < 自身 252 日中位 → 2x 加碼,否則 1x
- DTP   = Wilder-ATR(14)% 的 250 日百分位;昨日 ≥ top-4%(發瘋日)→ 今日空手
- 進場 T+1、成本 2bps/單邊。時序安全 by construction(exposure.shift(1)、DTP 用 t-1)。

唯一輸入 = 價格指數 OHLC(Yahoo ^TWII)+ MOVE(Yahoo ^MOVE)。不依賴 finlab。
與 monorepo `scripts/research/txd_trend_movevol_dtp.py` 邏輯逐位元一致(seed 重建 max|diff|=0)。

會計口徑(訊號規則凍結,不在此改):
- 官方 paper-lane 曲線 `pnl`/`strategy`/`nav` 維持既有 T+1 收盤→收盤連續口徑,
  避免改寫 live 紙上追蹤與 golden 錨點。
- `pnl_next_open`/`nav_next_open` 是次日開盤成交的對帳曲線:隔夜跳空仍由舊倉
  (`exposure.shift(2)`)承擔,開盤調倉後的日盤報酬才由新倉(`exposure.shift(1)`)承擔。
  這與文件上的「收盤算訊號、下一交易日開盤成交」一致;不得把新訊號套進前一日收盤成交。
"""
from __future__ import annotations
import numpy as np
import pandas as pd

# 凍結參數(原作者值 / 標準 ATR 預設;改這裡 = 改策略 → 觸發 audit-on-change gate)
ATR_WIN, DTP_LOOKBACK, DTP_THRESH = 14, 250, 0.96
COST_PER_SIDE = 0.0002  # 2bps/單邊


def build_curve(taiex: pd.DataFrame, move: pd.Series) -> pd.DataFrame:
    """taiex: DataFrame(index=date, cols 至少含 high/low/close);move: Series(index=date)。
    回傳 curve DataFrame(strategy/benchmark/exposure/pnl/nav/dtp_gated),index=交易日。"""
    idx = taiex["close"].dropna().astype(float)
    hi = taiex["high"].reindex(idx.index).astype(float)
    lo = taiex["low"].reindex(idx.index).astype(float)
    cal = idx.index
    ret = idx.pct_change().clip(-0.1, 0.1).fillna(0.0)
    mv = move.reindex(cal, method="ffill")

    # 訊號(TX 基底)
    spine = pd.concat(
        [(idx > idx.rolling(w).mean()).astype(float) for w in (60, 120, 200)], axis=1
    ).mean(axis=1)
    lev = pd.Series(
        np.where(mv < mv.rolling(252, min_periods=120).quantile(0.5), 2.0, 1.0), index=cal
    )
    raw_exposure = (spine * lev).clip(0, 2)

    # DTP% 高波動關機濾網(Wilder RMA = 標準 ATR)
    tr = pd.concat(
        [hi - lo, (hi - idx.shift(1)).abs(), (lo - idx.shift(1)).abs()], axis=1
    ).max(axis=1)
    atr_pct = tr.ewm(alpha=1 / ATR_WIN, adjust=False).mean() / idx * 100
    dtp = atr_pct.rolling(DTP_LOOKBACK).apply(lambda x: (x.iloc[-1] >= x).mean(), raw=False)
    gate_sig = dtp.lt(DTP_THRESH) | dtp.isna()  # gate[D]=D 收盤判 D+1 可否交易;warmup(dtp=NaN)→可交易(原 .fillna(True) 是 no-op,誤把 1999 暖機日鎖成空手)
    exposure = raw_exposure * gate_sig

    # 官方 paper-lane 回測(進場 T+1,pos=訊號 shift1=實際持倉;收盤→收盤連續口徑)
    pos = exposure.shift(1).fillna(0.0)
    pnl = pos * ret - pos.diff().abs().fillna(0) * COST_PER_SIDE
    nav = (1 + pnl).cumprod()
    bench = (1 + ret).cumprod()

    pnl_next_open = next_open_pnl(taiex, exposure)
    nav_next_open = (1 + pnl_next_open).cumprod()

    return pd.DataFrame(
        {
            "strategy": nav,
            "benchmark": bench,
            "exposure": exposure,
            "pnl": pnl,
            "nav": nav,
            "dtp_gated": (~gate_sig.astype(bool)).astype(int),
            "pnl_next_open": pnl_next_open,
            "nav_next_open": nav_next_open,
        }
    )


def next_open_pnl(taiex: pd.DataFrame, exposure: pd.Series) -> pd.Series:
    """次日開盤成交的收盤盯市 PnL(對帳用,不改訊號)。

    時序:
    - D-1 收盤算出 exposure[D-1](MOVE 在 D 開盤前才定案)
    - D 開盤才成交到 exposure[D-1]
    - 因此 D 日隔夜(close[D-1]→open[D])仍持有 exposure[D-2]
    - D 日日盤(open[D]→close[D])持有 exposure[D-1]
    - 成本在開盤調倉時扣 |Δpos| × 2bps

    若把 exposure[D-1] 套進整天 close[D-1]→close[D],等於假設前一日收盤已成交,
    會把隔夜跳空記到尚未能成交的新倉上。

    邊界語意:
    - 缺 `open` = 開在昨收(整日報酬進 `day`),不可讓 overnight/day 歸零卻照扣 turnover 成本。
    - 漲跌停是對**昨收**夾,不是對開盤:夾價格(open、close 各對昨收夾 ±10%)而不夾腿 →
      兩腿自然有界,開盤跳空跌停後拉回平盤(日盤 +11.1%)不會被剪成 +10%。
    """
    idx = taiex["close"].dropna().astype(float)
    prev = idx.shift(1)
    opn = taiex["open"].reindex(idx.index).astype(float).fillna(prev)
    opn = opn.clip(lower=prev * 0.9, upper=prev * 1.1)
    cls = idx.clip(lower=prev * 0.9, upper=prev * 1.1)
    overnight = (opn / prev - 1.0).fillna(0.0)
    day = (cls / opn - 1.0).fillna(0.0)
    pos_overnight = exposure.shift(2).reindex(idx.index).fillna(0.0)
    pos_day = exposure.shift(1).reindex(idx.index).fillna(0.0)
    turnover = (pos_day - pos_overnight).abs().fillna(0.0)
    return (pos_overnight * overnight + pos_day * day - turnover * COST_PER_SIDE).reindex(idx.index)
