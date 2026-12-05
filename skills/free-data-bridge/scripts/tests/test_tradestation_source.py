"""Tests for the TradeStation source (fake tool module, no network, no credentials)."""

from __future__ import annotations

from pathlib import Path

import pytest
import run_with_free_data as runner
import tradestation_source as tss


class FakeTool:
    def __init__(self, fail: set[str] | None = None) -> None:
        self.paths: list[tuple[str, dict]] = []
        self.fail = fail or set()

    def api_get(self, path: str, params: dict) -> dict:
        self.paths.append((path, params))
        sym = path.rsplit("/", 1)[1]
        if sym in self.fail:
            raise RuntimeError(f"404 on {path}")
        return {
            "Bars": [
                {
                    "TimeStamp": "2026-12-04T21:00:00Z",
                    "Open": "2",
                    "High": "3",
                    "Low": "1",
                    "Close": "2.5",
                    "TotalVolume": "100",
                },
                {
                    "TimeStamp": "2026-12-03T21:00:00Z",
                    "Open": "1",
                    "High": "2",
                    "Low": "1",
                    "Close": "1.5",
                    "TotalVolume": "90",
                },
            ]
        }


class FakeFallback:
    name = "yahoo"

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def fetch_bars(self, symbols: list[str]) -> dict:
        self.calls.append(list(symbols))
        return {
            s: [{"date": "2026-12-04", "open": 1, "high": 1, "low": 1, "close": 9, "volume": 1}]
            for s in symbols
        }

    def profile(self, symbol: str) -> dict:
        return {"symbol": symbol, "sector": "Tech"}


def test_symbol_mapping() -> None:
    assert tss.ts_symbol("^GSPC") == "$SPX.X"
    assert tss.ts_symbol("BRK-B") == "BRK.B"
    assert tss.ts_symbol("^IXIC", {"^IXIC": "$COMPX"}) == "$COMPX"
    assert tss.parse_overrides("^IXIC=$COMPX, ^DJI=$DJI") == {"^IXIC": "$COMPX", "^DJI": "$DJI"}


def test_bars_sorted_and_typed() -> None:
    rows = tss.bars_from_tradestation(FakeTool().api_get("/marketdata/barcharts/SPY", {})["Bars"])
    assert [r["date"] for r in rows] == ["2026-12-03", "2026-12-04"]
    assert rows[-1]["close"] == 2.5 and rows[-1]["volume"] == 100.0


def test_fetch_uses_barcharts_and_falls_back(tmp_path: Path) -> None:
    tool, fb = FakeTool(fail={"%24COMPX"}), FakeFallback()
    src = tss.TradeStationSource(years=1, fallback=fb, tool=tool)
    out = src.fetch_bars(["^GSPC", "^IXIC"])
    assert out["^GSPC"][-1]["close"] == 2.5
    assert out["^IXIC"][-1]["close"] == 9  # came from the fallback
    assert fb.calls == [["^IXIC"]]
    assert all(p.startswith("/marketdata/barcharts/") for p, _ in tool.paths)
    assert tool.paths[0][1] == {"interval": 1, "unit": "Daily", "barsback": 252}
    assert src.source_of("^GSPC") == "tradestation"
    assert src.source_of("^IXIC") == "yahoo"


def test_default_index_symbols_match_tradestation() -> None:
    # Live check 2026-12-05: TradeStation rejected $COMPQ; it lists the Nasdaq Composite as $COMPX.
    assert tss.ts_symbol("^IXIC") == "$COMPX"
    assert tss.ts_symbol("^RUT") == "$RUT"


def test_pack_labels_fallback_source(tmp_path: Path) -> None:
    import json

    import run_with_free_data as runner

    src = tss.TradeStationSource(years=1, fallback=FakeFallback(), tool=FakeTool(fail={"%24COMPX"}))
    pack = runner.DataPack(tmp_path, source=src)
    pack.bars("^GSPC")
    pack.bars("^IXIC")

    def label(sym: str) -> str:
        return json.loads((tmp_path / "prices" / f"{sym}.json").read_text())["source"]

    assert label("^GSPC") == "tradestation"
    assert label("^IXIC") == "yahoo"


def test_refuses_non_market_data_paths() -> None:
    src = tss.TradeStationSource(tool=FakeTool())
    with pytest.raises(RuntimeError):
        src._get("/brokerage/accounts", {})


def test_missing_tool_exits_2(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        tss.load_tool(tmp_path)
    assert exc.value.code == 2


def test_load_tool_imports_api_get(tmp_path: Path) -> None:
    (tmp_path / "tradestation.py").write_text(
        "def api_get(path, params=None):\n    return {'Bars': []}\n"
    )
    assert tss.load_tool(tmp_path).api_get("/x") == {"Bars": []}


def test_pack_caches_tradestation_bars(tmp_path: Path) -> None:
    src = tss.TradeStationSource(tool=FakeTool(), fallback=FakeFallback())
    pack = runner.DataPack(tmp_path, src)
    (q,) = pack.route("https://financialmodelingprep.com/stable/quote", {"symbol": "^GSPC"}).json()
    assert q["price"] == 2.5
    assert '"source": "tradestation"' in (tmp_path / "prices" / "^GSPC.json").read_text()
    (prof,) = pack.route(
        "https://financialmodelingprep.com/stable/profile", {"symbol": "AAPL"}
    ).json()
    assert prof["sector"] == "Tech"


def test_tool_found_behind_wrapper_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tool_dir = tmp_path / "tool"
    tool_dir.mkdir()
    (tool_dir / "tradestation.py").write_text("def api_get(path, params=None):\n    return {}\n")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    wrapper = bin_dir / "tradestation"
    wrapper.write_text(f'#!/bin/sh\nexec python3 "{tool_dir / "tradestation.py"}" "$@"\n')
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.delenv("TRADESTATION_TOOL_DIR", raising=False)
    assert tss._tool_from_command() == tool_dir / "tradestation.py"
    assert tss.load_tool().api_get("/x") == {}
