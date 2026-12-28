"""Dashboard C-rule: 兩格(0.66 門檻)才動手,但目標 0x 一律列入。

- #46:live 0.33x → 0.0x flatten on 2026-11-06 被舊純 0.67 門檻吞掉(|0-0.33| < 0.67)。
- #48 ②:nav.json 訊號存兩位小數,0.67 ↔ 1.33(MOVE ×1↔×2 在 ⅔ 倉)差 0.66,也被吞 → 門檻改 0.66-1e-9。
- #48 ①:live nav.json 每日更新,測試先把 series 切到 date <= 2026-11-06 再餵 cTrades(),
  不再斷言「11-06 之後永不 re-entry」(下次 re-entry 必假紅)。
These tests execute the actual JS helpers from site/index.html.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "site" / "index.html"
NAV = ROOT / "site" / "data" / "nav.json"


def _extract_function(src: str, name: str) -> str:
    needle = f"function {name}("
    start = src.find(needle)
    assert start >= 0, f"site/index.html 缺少 function {name}()"
    i = src.find("{", start)
    assert i >= 0
    depth = 0
    for j, ch in enumerate(src[i:], i):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[start : j + 1]
    raise AssertionError(f"function {name}() 括號不平衡")


def _run_js(script: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node 不在 PATH,改由原始碼斷言覆蓋")
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
        fh.write(script)
        path = fh.name
    try:
        proc = subprocess.run(
            [node, path],
            check=False,
            capture_output=True,
            text=True,
            cwd=ROOT,
        )
    finally:
        Path(path).unlink(missing_ok=True)
    assert proc.returncode == 0, proc.stderr or proc.stdout
    return json.loads(proc.stdout)


@pytest.fixture(scope="module")
def html() -> str:
    return HTML.read_text()


def test_frontend_uses_shared_full_exit_helper(html):
    assert "function needsRebalance(" in html
    assert "needsRebalance(sig,held)" in html or "needsRebalance(sig, held)" in html
    assert "needsRebalance(SIG.target_exposure,my)" in html or "needsRebalance(SIG.target_exposure, my)" in html
    assert "needsRebalance(t,myv)" in html or "needsRebalance(t, myv)" in html
    # 舊的純 0.67 判斷不該再單獨決定是否調倉
    assert "Math.abs(sig-held)>=0.67-1e-9" not in html
    assert "ad>=0.67-1e-9" not in html
    assert "Math.abs(myv-t)>=0.67-1e-9" not in html
    assert "平倉到 0x 一律列入" in html
    assert "0.33x → 0x" in html


def test_needs_rebalance_full_exit_and_one_notch(html):
    helper = _extract_function(html, "needsRebalance")
    result = _run_js(
        helper
        + """
const cases = {
  exit_033: needsRebalance(0, 0.33),
  exit_067: needsRebalance(0, 0.67),
  already_flat: needsRebalance(0, 0),
  one_notch_down: needsRebalance(0.33, 0.67),
  one_notch_up: needsRebalance(0.67, 0.33),
  two_notch: needsRebalance(0.33, 1.0),
  enter_033: needsRebalance(0.33, 0),
};
process.stdout.write(JSON.stringify(cases));
"""
    )
    assert result["exit_033"] is True
    assert result["exit_067"] is True
    assert result["already_flat"] is False
    assert result["one_notch_down"] is False
    assert result["one_notch_up"] is False
    assert result["two_notch"] is True
    assert result["enter_033"] is False


def test_ctrades_records_2026_11_06_full_exit(html):
    """#48 ①:斷言對象是「2026-11-06 這筆 0.33x → 0x 平倉」,不是「之後永不 re-entry」。

    live nav.json 每日更新;策略 flatten → re-entry 多在數週內發生,第一次 0→0.67 就是正確行為的假紅。
    做法:先在 series 尾端 append 一筆 11-06 之後 0.67 的合成 row(模擬 re-entry、當迴歸哨兵),
    再把全 series 切到 date <= '2026-11-06' 餵 cTrades();底下的斷言一行不動。
    """
    helper = _extract_function(html, "needsRebalance")
    ctrades = _extract_function(html, "cTrades")
    result = _run_js(
        helper
        + "\n"
        + ctrades
        + f"""
const fs = require('fs');
const NAV = JSON.parse(fs.readFileSync({json.dumps(str(NAV))}, 'utf8'));
const S = NAV.series;
// ①-a 合成 re-entry 哨兵:11-06 之後 append 一筆 0.67(若有人把下面的切片拿掉,這筆會讓 last/after 斷言炸掉)
S.date.push('2026-11-09'); S.exposure_signal.push(0.67); S.move_mult.push(1); S.dtp_gated.push(0);
// ①-b 切到 <= 2026-11-06:測試不再綁 live 資料「11-06 之後永不 re-entry」
const cut = S.date.findIndex(d => d > '2026-11-06');  // 第一根 > 11-06 的索引 = <= 11-06 的根數(前面已 push 保證找得到)
for (const k of Object.keys(S)) if (Array.isArray(S[k])) S[k].length = cut;
const rows = cTrades();
const hit = rows.find(r => r.date === '2026-11-06') || null;
const oct30 = rows.find(r => r.date === '2026-10-30') || null;
const after = rows.filter(r => r.date > '2026-11-06' && r.date <= '2026-12-24');
process.stdout.write(JSON.stringify({{hit, oct30, after, n: rows.length, last: rows[rows.length-1]}}));
"""
    )
    assert result["oct30"] == {
        "date": "2026-10-30",
        "from": 1,
        "to": 0.33,
        "why": "趨勢燈數變化",
    }
    hit = result["hit"]
    assert hit is not None, "調倉日誌應列出 2026-11-06 的 0.33x → 0x 平倉"
    assert hit["from"] == 0.33
    assert hit["to"] == 0
    assert hit["why"] == "🚨 DTP 高波動關機 → 空手"
    assert result["after"] == [], "平倉後 held 應為 0,不該把後續空手日重複記成調倉"
    assert result["last"]["date"] == "2026-11-06"
    assert result["last"]["to"] == 0


def test_ctrades_synthetic_033_to_zero(html):
    helper = _extract_function(html, "needsRebalance")
    ctrades = _extract_function(html, "cTrades")
    result = _run_js(
        helper
        + "\n"
        + ctrades
        + """
const NAV = {series:{
  date:['2026-01-02','2026-01-03','2026-01-06','2026-01-07'],
  exposure_signal:[1.0, 0.33, 0.0, 0.0],
  move_mult:[1,1,1,1],
  dtp_gated:[0,0,0,0],
}};
process.stdout.write(JSON.stringify(cTrades()));
"""
    )
    assert result == [
        {"date": "2026-01-02", "from": 0, "to": 1, "why": "趨勢燈數變化"},
        {"date": "2026-01-03", "from": 1, "to": 0.33, "why": "趨勢燈數變化"},
        {"date": "2026-01-06", "from": 0.33, "to": 0, "why": "趨勢燈數變化"},
    ]


def test_needs_rebalance_two_notch_067_133_not_swallowed(html):
    """#48 ②:0.67 ↔ 1.33 差 0.66(兩位小數存的兩格),舊門檻 0.67-1e-9 會吞掉;一格(含 0.33→0.67=0.34)仍不列。"""
    helper = _extract_function(html, "needsRebalance")
    result = _run_js(
        helper
        + """
const cases = {
  up_067_to_133:   needsRebalance(1.33, 0.67),   // 兩格 0.66 → 要動(本票修的)
  down_133_to_067: needsRebalance(0.67, 1.33),   // 兩格 0.66 → 要動(本票修的)
  one_033_to_067:  needsRebalance(0.67, 0.33),   // 一格 0.34 → 不動
  one_067_to_033:  needsRebalance(0.33, 0.67),   // 一格 0.34 → 不動
  one_100_to_133:  needsRebalance(1.33, 1.0),    // 一格 0.33 → 不動
  one_133_to_100:  needsRebalance(1.0, 1.33),    // 一格 0.33 → 不動
  two_000_to_067:  needsRebalance(0.67, 0),      // 兩格 0.67 → 要動(既有行為不變)
  two_033_to_100:  needsRebalance(1.0, 0.33),    // 兩格 0.67 → 要動(既有行為不變)
  two_133_to_200:  needsRebalance(2.0, 1.33),    // 兩格 0.67 → 要動(既有行為不變)
  exit_067_to_000: needsRebalance(0, 0.67),      // 平倉一律列入
};
process.stdout.write(JSON.stringify(cases));
"""
    )
    assert result == {
        "up_067_to_133": True,
        "down_133_to_067": True,
        "one_033_to_067": False,
        "one_067_to_033": False,
        "one_100_to_133": False,
        "one_133_to_100": False,
        "two_000_to_067": True,
        "two_033_to_100": True,
        "two_133_to_200": True,
        "exit_067_to_000": True,
    }


def test_ctrades_synthetic_lists_067_133_switch_skips_one_notch(html):
    """#48 ②:cTrades() 在 0.67→1.33 / 1.33→0.67 兩格轉移各列一筆;0.67→0.33、0.33→0.67 一格不列。"""
    helper = _extract_function(html, "needsRebalance")
    ctrades = _extract_function(html, "cTrades")
    result = _run_js(
        helper
        + "\n"
        + ctrades
        + """
const NAV = {series:{
  date:['2026-01-02','2026-01-03','2026-01-06','2026-01-07','2026-01-08'],
  //            0→0.67   0.67→1.33  1.33→0.67  0.67→0.33  0.33→0.67
  //            兩格     兩格(修)   兩格(修)   一格       一格
  exposure_signal:[0.67,     1.33,       0.67,       0.33,       0.67],
  move_mult:[1,2,1,1,1],
  dtp_gated:[0,0,0,0,0],
}};
const rows = cTrades().map(({date,from,to}) => ({date,from,to}));
process.stdout.write(JSON.stringify(rows));
"""
    )
    assert result == [
        {"date": "2026-01-02", "from": 0, "to": 0.67},
        {"date": "2026-01-03", "from": 0.67, "to": 1.33},  # ← 舊門檻吞掉的那筆
        {"date": "2026-01-06", "from": 1.33, "to": 0.67},  # ← 反向也列
    ]
