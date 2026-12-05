"""Tests for tv_pack.py and run_with_free_data.py (fictional data, no network)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import run_with_free_data as runner
import tv_pack

# 2026-12-03 and 2026-12-04 regular-session opens (14:30 UTC).
T1, T2 = 1796308200, 1796394600


def _ohlcv(symbol: str, columns: bool = True) -> dict:
    if columns:
        bars = {
            "t": [T1, T2],
            "o": [100, 102],
            "h": [103, 104],
            "l": [99, 100],
            "c": [102, 101],
            "v": [10, 20],
        }
    else:
        bars = [
            {"t": T1, "o": 100, "h": 103, "l": 99, "c": 102, "v": 10},
            {"t": T2, "o": 102, "h": 104, "l": 100, "c": 101, "v": 20},
        ]
    return {"success": True, "symbol": symbol, "interval": "1D", "bars": bars}


@pytest.mark.parametrize("columns", [True, False])
def test_add_ohlcv_maps_symbol_and_dates(tmp_path: Path, columns: bool) -> None:
    out = tv_pack.add_ohlcv(tmp_path, _ohlcv("SP:SPX", columns))
    data = json.loads(out.read_text())
    assert out.name == "^GSPC.json"
    assert [b["date"] for b in data["bars"]] == ["2026-12-03", "2026-12-04"]
    assert data["bars"][-1]["close"] == 101.0


def test_symbol_mapping() -> None:
    assert tv_pack.tv_to_fmp_symbol("NYSE:BRK.B") == "BRK-B"
    assert tv_pack.tv_to_fmp_symbol("NASDAQ:IXIC") == "^IXIC"
    assert tv_pack.tv_to_fmp_symbol("AMEX:SPY") == "SPY"


def test_merge_newer_bar_wins(tmp_path: Path) -> None:
    tv_pack.add_ohlcv(tmp_path, _ohlcv("AMEX:SPY"))
    newer = {
        "success": True,
        "symbol": "AMEX:SPY",
        "bars": [{"t": T2, "o": 1, "h": 1, "l": 1, "c": 55, "v": 1}],
    }
    data = json.loads(tv_pack.add_ohlcv(tmp_path, newer).read_text())
    assert len(data["bars"]) == 2 and data["bars"][-1]["close"] == 55.0


def test_rejects_intraday(tmp_path: Path) -> None:
    payload = _ohlcv("AMEX:SPY") | {"interval": "1h"}
    with pytest.raises(SystemExit):
        tv_pack.add_ohlcv(tmp_path, payload)


def test_econ_rows() -> None:
    rows = tv_pack.econ_rows(
        {
            "result": [
                {
                    "date": "2026-12-04T13:30:00.000Z",
                    "country": "US",
                    "currency": "USD",
                    "title": "Non Farm Payrolls",
                    "importance": 1,
                    "actual": -6,
                    "forecast": 90,
                    "previous": 144,
                    "scale": "K",
                }
            ]
        }
    )
    assert rows[0]["date"] == "2026-12-04 13:30:00"
    assert rows[0]["impact"] == "High" and rows[0]["estimate"] == 90


@pytest.fixture()
def pack(tmp_path: Path) -> runner.DataPack:
    tv_pack.add_ohlcv(tmp_path, _ohlcv("SP:SPX"))
    tv_pack.add_econ(
        tmp_path,
        {
            "result": [
                {"date": "2026-12-04T13:30:00Z", "country": "US", "title": "CPI", "importance": 0}
            ]
        },
    )
    return runner.DataPack(tmp_path)


def test_stable_history_most_recent_first(pack: runner.DataPack) -> None:
    resp = pack.route(
        "https://financialmodelingprep.com/stable/historical-price-eod/full",
        {"symbol": "^GSPC", "from": "2026-01-01", "to": "2026-12-31", "apikey": "x"},
    )
    rows = resp.json()
    assert resp.status_code == 200
    assert [r["date"] for r in rows] == ["2026-12-04", "2026-12-03"]
    assert rows[0]["symbol"] == "^GSPC"


def test_v3_history_timeseries(pack: runner.DataPack) -> None:
    data = pack.route(
        "https://financialmodelingprep.com/api/v3/historical-price-full/%5EGSPC", {"timeseries": 1}
    ).json()
    assert data["symbol"] == "^GSPC" and len(data["historical"]) == 1


def test_quote_from_bars(pack: runner.DataPack) -> None:
    (q,) = pack.route("https://financialmodelingprep.com/stable/quote", {"symbol": "^GSPC"}).json()
    assert q["price"] == 101.0 and q["previousClose"] == 102.0
    assert q["yearHigh"] == 104.0 and q["priceAvg50"] is None


def test_unknown_symbol_and_endpoint(pack: runner.DataPack) -> None:
    assert (
        pack.route("https://financialmodelingprep.com/stable/quote", {"symbol": "ZZZZ"}).json()
        == []
    )
    resp = pack.route(
        "https://financialmodelingprep.com/stable/income-statement", {"symbol": "^GSPC"}
    )
    assert resp.status_code == 404
    assert "income-statement" in pack.summary() and "ZZZZ" in pack.summary()


def test_econ_window(pack: runner.DataPack) -> None:
    rows = pack.route(
        "https://financialmodelingprep.com/stable/economic-calendar",
        {"from": "2026-12-04", "to": "2026-12-04"},
    ).json()
    assert [r["event"] for r in rows] == ["CPI"]


def test_install_blocks_other_hosts(pack: runner.DataPack, monkeypatch: pytest.MonkeyPatch) -> None:
    import requests

    monkeypatch.setattr(requests.sessions.Session, "request", requests.sessions.Session.request)
    monkeypatch.setattr(requests, "get", requests.get)
    monkeypatch.setattr(requests, "request", requests.request)
    runner.install(pack)
    with pytest.raises(RuntimeError):
        requests.get("https://example.com/")
    resp = requests.Session().get(
        "https://financialmodelingprep.com/stable/quote", params={"symbol": "^GSPC"}
    )
    assert resp.status_code == 200 and resp.json()[0]["symbol"] == "^GSPC"
    assert (
        requests.Session().post("https://financialmodelingprep.com/stable/quote").status_code == 405
    )


def test_runner_executes_script(
    tmp_path: Path,
    pack: runner.DataPack,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import requests

    monkeypatch.setattr(requests.sessions.Session, "request", requests.sessions.Session.request)
    monkeypatch.setattr(requests, "get", requests.get)
    monkeypatch.setattr(requests, "request", requests.request)
    monkeypatch.delenv("FMP_API_KEY", raising=False)
    script = tmp_path / "skill.py"
    script.write_text(
        "import os, requests, sys\n"
        "r = requests.Session().get('https://financialmodelingprep.com/stable/quote', params={'symbol': sys.argv[1]})\n"
        "print('PRICE', r.json()[0]['price'], os.environ['FMP_API_KEY'])\n"
    )
    monkeypatch.setattr("sys.argv", ["x"])
    assert runner.main(["--pack", str(pack.root), "--script", str(script), "--", "^GSPC"]) == 0
    assert f"PRICE 101.0 {runner.PLACEHOLDER_KEY}" in capsys.readouterr().out
