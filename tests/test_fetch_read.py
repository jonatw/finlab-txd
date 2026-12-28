"""fetch._read():清掉無效交易日後「順便寫回」時,須對齊 crosscheck 的 rounding
(taiex/move 2 位、etf 4 位),否則下次 rewrite 會出純格式 diff(#44 🟢)。沒清掉任何列就不動檔。"""
import pandas as pd
import pytest

from src import fetch

# 2026-09-18 週五 = 正當交易日;2026-09-20 週日 = Yahoo 曾回傳的壞 bar(TWSE 無週日盤、MOVE 無週末值)
GOOD, BAD = "2026-09-18", "2026-09-20"


def _write(tmp_path, name, rows, dates=(GOOD, BAD)):
    df = pd.DataFrame(rows, index=pd.to_datetime(list(dates)))
    df.index.name = "date"
    df.to_csv(tmp_path / name)
    return df


@pytest.mark.parametrize("name,nd,rows", [
    ("taiex_twii.csv", 2, {"open": [6310.412345, 7000.1], "high": [6400.123456, 7100.1],
                           "low": [6200.987654, 6900.1], "close": [6152.435678, 7050.1]}),
    ("move.csv", 2, {"move": [120.213456, 85.051234]}),
    ("etf_0050.csv", 4, {"adj": [35.97041234, 693.77471234]}),
])
def test_read_rewrite_rounds_like_crosscheck(tmp_path, monkeypatch, name, nd, rows):
    monkeypatch.setattr(fetch, "RAW", tmp_path)
    df = _write(tmp_path, name, rows)
    out = fetch._read(name)
    assert list(out.index) == [pd.Timestamp(GOOD)], "週日 bar 必須被清掉"
    on_disk = pd.read_csv(tmp_path / name)
    assert list(pd.to_datetime(on_disk["date"])) == [pd.Timestamp(GOOD)]
    for c in rows:
        assert float(on_disk[c].iloc[0]) == round(float(df[c].iloc[0]), nd), f"{name}.{c} 寫回未對齊 {nd} 位"
        assert float(out[c].iloc[0]) == round(float(df[c].iloc[0]), nd), "記憶體須與磁碟一致"


def test_read_leaves_file_untouched_when_nothing_dropped(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch, "RAW", tmp_path)
    _write(tmp_path, "move.csv", {"move": [120.213456, 85.051234]}, dates=(GOOD, "2026-09-17"))
    before = (tmp_path / "move.csv").read_text()
    out = fetch._read("move.csv")
    assert (tmp_path / "move.csv").read_text() == before, "沒清掉列就不該重寫檔"
    assert float(out["move"].iloc[0]) == 120.213456
