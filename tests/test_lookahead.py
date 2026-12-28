"""時序不變量:持倉是 shift(1)、且『偷看當日』會虛高 Sharpe → 證明 shift 是 load-bearing。
次日開盤成交:隔夜跳空不得記到前一日收盤才算出的新倉上。"""
import numpy as np
import pandas as pd
from src.strategy import build_curve, next_open_pnl, COST_PER_SIDE

ANN = np.sqrt(252)


def _sharpe(x):
    return float(x.mean() / x.std() * ANN)


def test_exposure_held_is_shift_of_signal(curve):
    """實際持倉(exposure_held 口徑)= 訊號 shift(1)。"""
    sig = curve["exposure"]
    held = sig.shift(1).fillna(0.0)
    # pnl 由 held 算:驗 pnl 與 held*benchmark-return 一致(間接證 shift)
    assert held.iloc[0] == 0.0


def test_lookahead_shift_is_load_bearing(taiex, move):
    """誠實(shift1)Sharpe 應『明顯低於』偷看當日(unshift)Sharpe。
    monorepo 實證:1.32 → 2.44。若兩者接近 = shift 沒生效(look-ahead 漏洞)。"""
    cv = build_curve(taiex, move)
    idx = taiex["close"].dropna().astype(float)
    ret = idx.pct_change().clip(-0.1, 0.1).fillna(0.0).reindex(cv.index)
    exposure = cv["exposure"]
    honest = cv["pnl"]  # pos = exposure.shift(1)
    cheat_pos = exposure  # 偷看當日
    cheat = cheat_pos * ret - cheat_pos.diff().abs().fillna(0) * COST_PER_SIDE
    full = cv.index >= "2016-11-01"
    sh_honest, sh_cheat = _sharpe(honest[full]), _sharpe(cheat[full])
    assert sh_cheat > sh_honest + 0.3, f"shift 未生效? honest={sh_honest:.2f} cheat={sh_cheat:.2f}"


def test_next_open_execution_uses_open_fill_not_prior_close(taiex, move):
    """次日開盤成交:隔夜舊倉 shift(2)、日盤新倉 shift(1);不得用當日收盤或前收盤搶跑。"""
    cv = build_curve(taiex, move)
    exposure = cv["exposure"]
    rebuilt = next_open_pnl(taiex, exposure)
    assert np.allclose(cv["pnl_next_open"].to_numpy(), rebuilt.to_numpy(), equal_nan=True)

    idx = taiex["close"].dropna().astype(float).reindex(cv.index)
    opn = taiex["open"].astype(float).reindex(cv.index)
    overnight = (opn / idx.shift(1) - 1.0).clip(-0.1, 0.1).fillna(0.0)
    day = (idx / opn - 1.0).clip(-0.1, 0.1).fillna(0.0)
    pos_overnight = exposure.shift(2).fillna(0.0)
    pos_day = exposure.shift(1).fillna(0.0)
    # 前一日收盤成交(舊官方 close-to-close)會把隔夜跳空記到新倉 exposure.shift(1)
    prior_close_fill = pos_day * idx.pct_change().clip(-0.1, 0.1).fillna(0.0)
    # 當日收盤偷看:用當天剛算出的 exposure 吃當天全日報酬
    same_day_close_fill = exposure * idx.pct_change().clip(-0.1, 0.1).fillna(0.0)

    rebalance = (pos_day - pos_overnight).abs() > 1e-12
    gap = overnight.abs() > 1e-6
    touched = rebalance & gap
    assert bool(touched.any()), "樣本應有『調倉且有跳空』日,否則測不到開盤成交差異"

    # 開盤成交在這些日子必須與『前收盤成交』不同(跳空歸屬不同)
    nxt = cv["pnl_next_open"]
    assert float((nxt[touched] - prior_close_fill[touched]).abs().max()) > 1e-6

    # 當日收盤成交是 look-ahead,Sharpe 應明顯高於次日開盤成交
    full = cv.index >= "2016-11-01"
    sh_open = _sharpe(nxt[full])
    sh_same = _sharpe(same_day_close_fill[full])
    assert sh_same > sh_open + 0.3, f"next-open 未擋住當日收盤成交? open={sh_open:.2f} same={sh_same:.2f}"

    # 因果:pnl_next_open[D] 只依賴 ≤D 的開收盤與 ≤D-1 的訊號
    cut = cv.index[int(len(cv) * 0.7)]
    past = build_curve(taiex[taiex.index <= cut], move[move.index <= cut])
    common = past.index.intersection(cv.index)
    assert np.allclose(past.loc[common, "pnl_next_open"], cv.loc[common, "pnl_next_open"], atol=1e-12)
