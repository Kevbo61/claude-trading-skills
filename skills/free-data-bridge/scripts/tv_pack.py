#!/usr/bin/env python3
"""Build a local "data pack" from TradingView MCP responses.

Claude fetches data with the TradingView connector (get_ohlcv,
get_economic_calendar, run_screener), saves each raw JSON response to a file,
and this script converts it into the FMP-shaped files that
``run_with_free_data.py`` serves to FMP-based skills.

Pack layout::

    <pack>/prices/<FMP_SYMBOL>.json   {"symbol", "tv_symbol", "bars": [...]}  oldest first
    <pack>/econ_calendar.json         FMP economic-calendar rows
    <pack>/universe.json              {"source", "is_sp500", "rows": [...]}

Usage::

    tv_pack.py add-ohlcv    --pack tv-data --input raw.json [--symbol ^GSPC]
    tv_pack.py add-econ     --pack tv-data --input raw.json
    tv_pack.py add-universe --pack tv-data --input raw.json [--sp500]
    tv_pack.py status       --pack tv-data
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")

# TradingView symbol -> FMP symbol for the indexes the skills ask for.
TV_TO_FMP = {
    "SP:SPX": "^GSPC",
    "TVC:SPX": "^GSPC",
    "NASDAQ:IXIC": "^IXIC",
    "TVC:IXIC": "^IXIC",
    "NASDAQ:NDX": "^NDX",
    "DJ:DJI": "^DJI",
    "TVC:DJI": "^DJI",
    "CBOE:VIX": "^VIX",
    "TVC:VIX": "^VIX",
    "TVC:RUT": "^RUT",
    "RUSSELL:RUT": "^RUT",
    "CBOE:VIX3M": "^VIX3M",
    "TVC:VIX3M": "^VIX3M",
}
FMP_TO_TV = {}
for _tv, _fmp in TV_TO_FMP.items():
    FMP_TO_TV.setdefault(_fmp, _tv)


def tv_to_fmp_symbol(tv_symbol: str) -> str:
    """Map EXCHANGE:TICKER to the symbol an FMP skill would request."""
    tv_symbol = tv_symbol.strip()
    if tv_symbol.upper() in TV_TO_FMP:
        return TV_TO_FMP[tv_symbol.upper()]
    ticker = tv_symbol.split(":", 1)[-1]
    return ticker.replace(".", "-").upper()


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"ERROR: cannot read {path}: {exc}") from exc


def _unwrap(payload: Any) -> Any:
    """Accept a raw MCP result, or one wrapped as {"content": [{"text": "..."}]}."""
    if isinstance(payload, dict) and isinstance(payload.get("content"), list):
        for item in payload["content"]:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                try:
                    return json.loads(item["text"])
                except ValueError:
                    continue
    return payload


def _session_date(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(NY).date().isoformat()


def bars_from_ohlcv(payload: dict) -> list[dict]:
    """Convert get_ohlcv bars (rows or columns) to dated OHLCV rows, oldest first."""
    if payload.get("success") is False:
        raise SystemExit(f"ERROR: TradingView response was not successful: {payload.get('error')}")
    raw = payload.get("bars")
    rows: list[dict] = []
    if isinstance(raw, dict):  # columns
        n = len(raw.get("t", []))
        for key in ("o", "h", "l", "c"):
            if len(raw.get(key, [])) != n:
                raise SystemExit(f"ERROR: column {key!r} length does not match t[]")
        vol = raw.get("v") or [None] * n
        raw = [
            {
                "t": raw["t"][i],
                "o": raw["o"][i],
                "h": raw["h"][i],
                "l": raw["l"][i],
                "c": raw["c"][i],
                "v": vol[i],
            }
            for i in range(n)
        ]
    if not isinstance(raw, list):
        raise SystemExit("ERROR: response has no bars (expected get_ohlcv output)")
    for bar in raw:
        rows.append(
            {
                "date": _session_date(bar["t"]),
                "open": float(bar["o"]),
                "high": float(bar["h"]),
                "low": float(bar["l"]),
                "close": float(bar["c"]),
                "volume": float(bar["v"]) if bar.get("v") is not None else 0.0,
            }
        )
    rows.sort(key=lambda r: r["date"])
    return rows


def merge_bars(existing: list[dict], new: list[dict]) -> list[dict]:
    """Merge by date; newer data wins (the last bar may still have been forming)."""
    by_date = {r["date"]: r for r in existing}
    for r in new:
        by_date[r["date"]] = r
    return [by_date[d] for d in sorted(by_date)]


def add_ohlcv(pack: Path, payload: dict, symbol: str | None = None) -> Path:
    payload = _unwrap(payload)
    if payload.get("interval") not in (None, "1D", "D"):
        raise SystemExit(
            f"ERROR: only daily bars are supported, got interval {payload.get('interval')!r}"
        )
    tv_symbol = payload.get("symbol") or ""
    fmp_symbol = symbol or tv_to_fmp_symbol(tv_symbol)
    if not fmp_symbol:
        raise SystemExit("ERROR: cannot tell the symbol; pass --symbol")
    out = pack / "prices" / f"{fmp_symbol}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    existing = _load_json(out)["bars"] if out.exists() else []
    bars = merge_bars(existing, bars_from_ohlcv(payload))
    out.write_text(
        json.dumps({"symbol": fmp_symbol, "tv_symbol": tv_symbol, "bars": bars}), encoding="utf-8"
    )
    return out


_IMPORTANCE = {1: "High", 0: "Medium", -1: "Low"}


def econ_rows(payload: Any) -> list[dict]:
    payload = _unwrap(payload)
    events = payload.get("result", []) if isinstance(payload, dict) else payload
    rows = []
    for ev in events or []:
        when = datetime.fromisoformat(str(ev["date"]).replace("Z", "+00:00"))
        rows.append(
            {
                "date": when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "country": ev.get("country"),
                "event": ev.get("title") or ev.get("indicator"),
                "currency": ev.get("currency"),
                "previous": ev.get("previous"),
                "estimate": ev.get("forecast"),
                "actual": ev.get("actual"),
                "change": None,
                "impact": _IMPORTANCE.get(ev.get("importance"), "Low"),
                "changePercentage": None,
                "unit": ev.get("unit") or ev.get("scale"),
            }
        )
    return rows


def add_econ(pack: Path, payload: Any) -> Path:
    out = pack / "econ_calendar.json"
    pack.mkdir(parents=True, exist_ok=True)
    existing = _load_json(out) if out.exists() else []
    seen = {(r["date"], r["country"], r["event"]) for r in existing}
    merged = existing + [
        r for r in econ_rows(payload) if (r["date"], r["country"], r["event"]) not in seen
    ]
    merged.sort(key=lambda r: r["date"])
    out.write_text(json.dumps(merged), encoding="utf-8")
    return out


def universe_rows(payload: Any) -> list[dict]:
    payload = _unwrap(payload)
    data = payload.get("data", payload) if isinstance(payload, dict) else payload
    rows = data.get("rows", []) if isinstance(data, dict) else data
    out = []
    for r in rows or []:
        tv_symbol = r.get("symbol") or f"{r.get('exchange', '')}:{r.get('name', '')}"
        out.append(
            {
                "symbol": tv_to_fmp_symbol(tv_symbol),
                "tv_symbol": tv_symbol,
                "companyName": r.get("description") or r.get("name"),
                "name": r.get("description") or r.get("name"),
                "price": r.get("close"),
                "volume": r.get("volume"),
                "exchangeShortName": r.get("exchange"),
                "exchange": r.get("exchange"),
                "isEtf": False,
                "isActivelyTrading": True,
            }
        )
    return out


def add_universe(pack: Path, payload: Any, sp500: bool = False) -> Path:
    out = pack / "universe.json"
    pack.mkdir(parents=True, exist_ok=True)
    rows = universe_rows(payload)
    if out.exists():
        old = _load_json(out)
        have = {o["symbol"] for o in old["rows"]}
        rows = old["rows"] + [r for r in rows if r["symbol"] not in have]
        sp500 = sp500 or old.get("is_sp500", False)
    out.write_text(
        json.dumps({"source": "tradingview-screener", "is_sp500": sp500, "rows": rows}),
        encoding="utf-8",
    )
    return out


def status(pack: Path) -> dict:
    report: dict = {"pack": str(pack), "prices": {}, "econ_events": 0, "universe": 0}
    for f in sorted((pack / "prices").glob("*.json")):
        bars = _load_json(f)["bars"]
        report["prices"][f.stem] = {
            "bars": len(bars),
            "first": bars[0]["date"] if bars else None,
            "last": bars[-1]["date"] if bars else None,
        }
    if (pack / "econ_calendar.json").exists():
        report["econ_events"] = len(_load_json(pack / "econ_calendar.json"))
    if (pack / "universe.json").exists():
        report["universe"] = len(_load_json(pack / "universe.json")["rows"])
    return report


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("add-ohlcv", "add-econ", "add-universe"):
        sp = sub.add_parser(name)
        sp.add_argument("--pack", default="tv-data")
        sp.add_argument("--input", required=True, help="Saved raw TradingView response (JSON)")
        if name == "add-ohlcv":
            sp.add_argument(
                "--symbol", help="FMP symbol to file it under (default: mapped from the response)"
            )
        if name == "add-universe":
            sp.add_argument(
                "--sp500",
                action="store_true",
                help="Rows are the S&P 500 (serves sp500-constituent)",
            )
    st = sub.add_parser("status")
    st.add_argument("--pack", default="tv-data")
    args = p.parse_args(argv)
    pack = Path(args.pack)
    if args.cmd == "status":
        print(json.dumps(status(pack), indent=2))
        return 0
    payload = _load_json(Path(args.input))
    if args.cmd == "add-ohlcv":
        out = add_ohlcv(pack, payload, args.symbol)
    elif args.cmd == "add-econ":
        out = add_econ(pack, payload)
    else:
        out = add_universe(pack, payload, args.sp500)
    print(f"wrote {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
