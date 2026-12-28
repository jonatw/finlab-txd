"""Dashboard C-rule: 0.67 threshold, but a full exit to 0x always counts.

The live 0.33x → 0.0x flatten on 2026-11-06 was swallowed because |0-0.33| < 0.67.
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
    helper = _extract_function(html, "needsRebalance")
    ctrades = _extract_function(html, "cTrades")
    result = _run_js(
        helper
        + "\n"
        + ctrades
        + f"""
const fs = require('fs');
const NAV = JSON.parse(fs.readFileSync({json.dumps(str(NAV))}, 'utf8'));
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
