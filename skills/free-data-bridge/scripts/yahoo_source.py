"""Free daily price and profile data from Yahoo Finance (via yfinance).

Used by ``run_with_free_data.py --source yahoo``: when a skill asks for a
symbol the data pack does not hold (or holds stale), the bars are downloaded
here and saved into the pack, so a second run is instant.

Yahoo Finance data is free and unofficial: it can be delayed, revised, or
briefly unavailable. Prices are split-adjusted; ``adjClose`` is also
dividend-adjusted, matching the FMP fields the skills read.
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from typing import Any


def _require_yfinance() -> Any:
    try:
        import yfinance  # noqa: F401
    except ImportError:
        print(
            "ERROR: yfinance is not installed (needed for --source yahoo). "
            "Install this skill's dependencies: pip install -r requirements.txt",
            file=sys.stderr,
        )
        raise SystemExit(2) from None
    return yfinance


def last_weekday(today: date | None = None) -> date:
    d = today or date.today()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def is_stale(bars: list[dict] | None, today: date | None = None) -> bool:
    """True when the newest bar is older than the previous weekday."""
    if not bars:
        return True
    newest = date.fromisoformat(bars[-1]["date"])
    return newest < last_weekday(last_weekday(today) - timedelta(days=1))


def frame_to_bars(frame: Any) -> list[dict]:
    """Convert a yfinance OHLCV DataFrame to pack rows, oldest first."""
    rows = []
    if frame is None or len(frame) == 0:
        return rows
    for idx, r in frame.iterrows():
        close = r.get("Close")
        if close is None or close != close:  # NaN
            continue
        adj = r.get("Adj Close")
        rows.append(
            {
                "date": idx.date().isoformat() if hasattr(idx, "date") else str(idx)[:10],
                "open": float(r["Open"]),
                "high": float(r["High"]),
                "low": float(r["Low"]),
                "close": float(close),
                "adjClose": float(adj) if adj is not None and adj == adj else float(close),
                "volume": float(r["Volume"]) if r.get("Volume") == r.get("Volume") else 0.0,
            }
        )
    rows.sort(key=lambda b: b["date"])
    return rows


def _ticker_frame(frame: Any, symbol: str) -> Any:
    """Pick one ticker's columns from a yf.download result (flat or MultiIndex)."""
    if frame is None or len(frame) == 0:
        return None
    cols = frame.columns
    if getattr(cols, "nlevels", 1) > 1:
        for level in range(cols.nlevels):
            if symbol in cols.get_level_values(level):
                return frame.xs(symbol, axis=1, level=level)
        return None
    return frame


class YahooSource:
    """Downloads daily bars and basic profiles from Yahoo Finance."""

    name = "yahoo"

    def __init__(self, years: int = 3):
        self.years = years
        self.downloaded = 0
        self.failed: set[str] = set()

    def fetch_bars(self, symbols: list[str]) -> dict[str, list[dict]]:
        yf = _require_yfinance()
        symbols = [s for s in dict.fromkeys(symbols) if s not in self.failed]
        if not symbols:
            return {}
        print(
            f"[free-data-bridge] downloading {len(symbols)} symbol(s) from Yahoo Finance...",
            file=sys.stderr,
        )
        frame = yf.download(
            symbols,
            period=f"{self.years}y",
            interval="1d",
            auto_adjust=False,
            actions=False,
            group_by="ticker",
            threads=True,
            progress=False,
        )
        out: dict[str, list[dict]] = {}
        for sym in symbols:
            sub = _ticker_frame(frame, sym)
            bars = frame_to_bars(sub.dropna(how="all") if sub is not None else None)
            if bars:
                out[sym] = bars
                self.downloaded += 1
            else:
                self.failed.add(sym)
        return out

    def profile(self, symbol: str) -> dict | None:
        yf = _require_yfinance()
        try:
            info = yf.Ticker(symbol).info or {}
        except Exception as exc:  # network or parsing problems: treat as no data
            print(f"[free-data-bridge] Yahoo profile for {symbol} failed: {exc}", file=sys.stderr)
            return None
        if not info.get("symbol") and not info.get("shortName"):
            return None
        return {
            "symbol": symbol,
            "companyName": info.get("longName") or info.get("shortName"),
            "price": info.get("regularMarketPrice") or info.get("currentPrice"),
            "mktCap": info.get("marketCap"),
            "marketCap": info.get("marketCap"),
            "beta": info.get("beta"),
            "volAvg": info.get("averageVolume"),
            "averageVolume": info.get("averageVolume"),
            "sector": info.get("sector"),
            "industry": info.get("industry"),
            "exchange": info.get("exchange"),
            "exchangeShortName": info.get("exchange"),
            "country": info.get("country"),
            "isEtf": info.get("quoteType") == "ETF",
            "isActivelyTrading": True,
            "sharesOutstanding": info.get("sharesOutstanding"),
            "floatShares": info.get("floatShares"),
        }
