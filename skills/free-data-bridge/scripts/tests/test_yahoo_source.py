"""Tests for the Yahoo Finance source (fake source and DataFrames, no network)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import run_with_free_data as runner
import yahoo_source


def _bars(last: str) -> list[dict]:
    return [
        {
            "date": "2026-12-03",
            "open": 1,
            "high": 2,
            "low": 1,
            "close": 2,
            "adjClose": 1.9,
            "volume": 5,
        },
        {"date": last, "open": 2, "high": 3, "low": 2, "close": 3, "adjClose": 2.9, "volume": 6},
    ]


class FakeSource:
    name = "yahoo"

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def fetch_bars(self, symbols: list[str]) -> dict[str, list[dict]]:
        self.calls.append(list(symbols))
        return {s: _bars("2099-01-02") for s in symbols if s != "NOPE"}

    def profile(self, symbol: str) -> dict | None:
        return {"symbol": symbol, "sector": "Technology", "mktCap": 1e9}


def test_is_stale() -> None:
    sat = date(2026, 12, 5)
    assert yahoo_source.is_stale(None, sat)
    assert not yahoo_source.is_stale(_bars("2026-12-04"), sat)
    assert not yahoo_source.is_stale(_bars("2026-12-03"), sat)
    assert yahoo_source.is_stale(_bars("2026-12-02"), sat)


def test_frame_to_bars_skips_nan_and_sorts() -> None:
    idx = pd.to_datetime(["2026-12-04", "2026-12-02", "2026-12-03"])
    frame = pd.DataFrame(
        {
            "Open": [1.0, 1.0, 1.0],
            "High": [2.0, 2.0, 2.0],
            "Low": [0.5, 0.5, 0.5],
            "Close": [1.5, float("nan"), 1.2],
            "Adj Close": [1.4, 1.0, 1.1],
            "Volume": [10, 10, 10],
        },
        index=idx,
    )
    rows = yahoo_source.frame_to_bars(frame)
    assert [r["date"] for r in rows] == ["2026-12-03", "2026-12-04"]
    assert rows[-1]["adjClose"] == 1.4


def test_missing_symbol_is_downloaded_and_cached(tmp_path: Path) -> None:
    src = FakeSource()
    pack = runner.DataPack(tmp_path, src)
    rows = pack.route(
        "https://financialmodelingprep.com/stable/historical-price-eod/full", {"symbol": "AAPL"}
    ).json()
    assert rows[0]["date"] == "2099-01-02" and rows[0]["adjClose"] == 2.9
    assert json.loads((tmp_path / "prices" / "AAPL.json").read_text())["source"] == "yahoo"
    # Fresh cache: a second pack does not download again.
    src2 = FakeSource()
    runner.DataPack(tmp_path, src2).bars("AAPL")
    assert src2.calls == []


def test_universe_is_fetched_in_one_batch(tmp_path: Path) -> None:
    (tmp_path / "universe.json").write_text(
        json.dumps(
            {
                "is_sp500": True,
                "rows": [{"symbol": s, "companyName": s} for s in ("AAA", "BBB", "CCC")],
            }
        )
    )
    src = FakeSource()
    pack = runner.DataPack(tmp_path, src)
    pack.bars("BBB")
    pack.bars("CCC")
    assert src.calls == [["AAA", "BBB", "CCC"]]


def test_failed_download_reports_symbol(tmp_path: Path) -> None:
    pack = runner.DataPack(tmp_path, FakeSource())
    assert (
        pack.route("https://financialmodelingprep.com/stable/quote", {"symbol": "NOPE"}).json()
        == []
    )
    assert "NOPE" in pack.summary()


def test_profile_from_source_is_cached(tmp_path: Path) -> None:
    pack = runner.DataPack(tmp_path, FakeSource())
    (prof,) = pack.route(
        "https://financialmodelingprep.com/stable/profile", {"symbol": "MSFT"}
    ).json()
    assert prof["sector"] == "Technology"
    assert (tmp_path / "profiles" / "MSFT.json").exists()


def test_profile_without_source_is_unavailable(tmp_path: Path) -> None:
    pack = runner.DataPack(tmp_path)
    assert (
        pack.route(
            "https://financialmodelingprep.com/stable/profile", {"symbol": "MSFT"}
        ).status_code
        == 404
    )


def _download_frame(symbols: list[str]) -> pd.DataFrame:
    idx = pd.to_datetime(["2026-12-03", "2026-12-04"])
    fields = {
        "Open": [1.0, 2.0],
        "High": [2.0, 3.0],
        "Low": [1.0, 2.0],
        "Close": [2.0, 3.0],
        "Adj Close": [1.9, 2.9],
        "Volume": [5, 6],
    }
    parts = {s: pd.DataFrame(fields, index=idx) for s in symbols}
    return pd.concat(parts, axis=1)  # MultiIndex (ticker, field), like group_by="ticker"


def test_fetch_bars_parses_multiindex(monkeypatch) -> None:
    import yfinance

    monkeypatch.setattr(yfinance, "download", lambda symbols, **_kw: _download_frame(list(symbols)))
    out = yahoo_source.YahooSource().fetch_bars(["AAA", "BBB"])
    assert set(out) == {"AAA", "BBB"} and out["BBB"][-1]["close"] == 3.0


def test_fetch_bars_single_symbol_and_missing(monkeypatch) -> None:
    import yfinance

    monkeypatch.setattr(yfinance, "download", lambda symbols, **_kw: _download_frame(["AAA"]))
    src = yahoo_source.YahooSource()
    out = src.fetch_bars(["AAA", "ZZZ"])
    assert list(out) == ["AAA"] and "ZZZ" in src.failed
